from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import DecimalField, F, Sum
from django.utils import timezone

# The quote and purchase-order discounts share this percentage limit
MAX_DISCOUNT_PERCENT = Decimal(25)
# Keep discount calculations precise to the nearest cent
CENT = Decimal("0.01")


# User class is the default Django user Class. We use this to take advantage of Django's
# built-in user authentication system and backend functions.
# Takes care of username, password, first name, last name, admin status
class User(AbstractUser):
    class Role(models.TextChoices):  # appended a role column to the user class
        SALES_ASSOCIATE = "sales_associate", "Sales Associate"
        HQ_EMPLOYEE = "hq_employee", "HQ Employee"
        ADMIN = "admin", "Admin"

    role = models.CharField(
        max_length=32, choices=Role.choices, default=Role.SALES_ASSOCIATE
    )

#Defines the Sales Associate table, inherets info such as name from User table
class SalesAssociate(models.Model):  # Sales Associate Class
    user = models.OneToOneField(User, on_delete=models.CASCADE, primary_key=True)
    accumulated_commission = models.DecimalField(  # Accumulated Commission as a decimal with 2 places and 10 max digits
        max_digits=10, decimal_places=2, default=0
    )
    commission_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=0
    )  # Commission Rate with 2 decimal places and 5 max digits

    def __str__(self):
        return str(
            self.user
        )  # When you call an sqlite3 command on an object, this is what it shows as

# Defines the Customer Table
class Customer(models.Model):
    name = models.CharField(max_length=200)
    city = models.CharField(max_length=200)
    street = models.CharField(max_length=200)
    contact = models.CharField(max_length=200)

    def __str__(self):
        return self.name

#Defines the Quote table
class Quote(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        FINALIZED = "finalized", "Finalized"
        SANCTIONED = "sanctioned", "Sanctioned"
        ORDERED = "ordered", "Ordered"

    class DiscountType(models.TextChoices):
        PERCENT = "percent", "Percent"
        FLAT = "flat", "Flat"

    class Priority(models.IntegerChoices):
        LOW = 1, "Low"
        NORMAL = 2, "Normal"
        HIGH = 3, "High"

    sales_associate = models.ForeignKey(
        SalesAssociate, on_delete=models.PROTECT, related_name="quotes"
    )  # sales_associate.quote_set -> sales_associate.quotes
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    status = models.CharField(max_length=32, choices=Status, default=Status.DRAFT)
    priority = models.IntegerField(choices=Priority.choices, default=Priority.NORMAL)
    discount_type = models.CharField(choices=DiscountType, default=DiscountType.FLAT)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # Keep sanction discounts separate so they can be replaced without losing quote discounts.
    sanction_discount_type = models.CharField(
        max_length=16, choices=DiscountType, default=DiscountType.FLAT
    )
    sanction_discount_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0
    )
    final_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_date = models.DateTimeField(default=timezone.now)

    # Helper function that can be called
    def calculate_discount(self, base_amount: Decimal) -> Decimal:
        return calculate_discount_amount(
            self.discount_type, self.discount_amount, base_amount
        )

    # Return the quote discount first and the editable sanction discount second.
    def discount_stages(self, quote_discount=None, sanction_discount=None):
        if quote_discount is None:
            quote_discount = (self.discount_type, self.discount_amount)
        if sanction_discount is None:
            sanction_discount = (
                self.sanction_discount_type,
                self.sanction_discount_amount,
            )
        return [quote_discount, sanction_discount]

    # Pre-discount total price
    def subtotal_price(self) -> Decimal:
        result = self.line_items.aggregate(  # Used Claude to generate the aggregate function because I didn't know how to use the F library (Vince)
            total_price=Sum(
                F("quantity") * F("price"),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            )
        )
        subtotal_cost = result["total_price"] or 0
        if subtotal_cost != 0:
            subtotal_cost = subtotal_cost.quantize(
                Decimal("0.01")
            )  # quantizing forces the resulting decimal to be within 2 decimal places
            return subtotal_cost
        subtotal_cost = Decimal("0.00")
        return subtotal_cost

    # Total price after applying discount
    def total_price(self) -> Decimal:
        subtotal = self.subtotal_price()
        combined_discount = calculate_combined_discount(
            subtotal, self.discount_stages()
        )
        return max(subtotal - combined_discount, Decimal("0.00"))

    def recalculate_final_price(self):
        self.final_price = self.total_price()
        self.save(update_fields=["final_price"])

    def __str__(self):
        return f"Quote #{self.pk} for {self.customer}"


def calculate_discount_amount(discount_type, discount_amount, base_amount):
    # Calculate percentages from the given base and cap flat discounts at that base
    discount_amount = Decimal(str(discount_amount))
    base_amount = Decimal(str(base_amount))
    if discount_type == Quote.DiscountType.PERCENT:
        return (base_amount * discount_amount / Decimal(100)).quantize(CENT)
    return min(discount_amount, base_amount)


def calculate_combined_discount(subtotal, discount_stages):
    subtotal = max(Decimal(str(subtotal)), Decimal("0.00"))
    total_percent = Decimal("0.00")
    flat_discount = Decimal("0.00")
    # Percentages add against the original subtotal; flat discounts add as dollar amounts.
    for discount_type, discount_amount in discount_stages:
        discount_amount = Decimal(str(discount_amount))
        if discount_type == Quote.DiscountType.PERCENT:
            total_percent += discount_amount
        else:
            flat_discount += min(discount_amount, subtotal)
    # Round the combined percentage once so stage-by-stage rounding cannot reject the cap.
    percentage_discount = (subtotal * total_percent / Decimal(100)).quantize(CENT)
    return min(percentage_discount + flat_discount, subtotal)


def maximum_discount_amount(subtotal):
    subtotal = Decimal(str(subtotal))
    # Round to currency precision so an exact percentage limit remains valid.
    return (subtotal * MAX_DISCOUNT_PERCENT / Decimal(100)).quantize(CENT)


# Inherets information from associated quote object
# Defines the Purchase Order table
class PurchaseOrder(models.Model):
    quote = models.OneToOneField(Quote, on_delete=models.CASCADE, primary_key=True)
    discount_type = models.CharField(
        choices=Quote.DiscountType, default=Quote.DiscountType.FLAT
    )
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    final_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # The time a quote was converted to a purchase order
    processing_date = models.DateTimeField(default=timezone.now)
    commission_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    def __str__(self):
        return f"PO #{self.pk}"

#Defines the Line Item table
class LineItem(models.Model):
    quote = models.ForeignKey(
        Quote, on_delete=models.CASCADE, related_name="line_items"
    )
    description = models.CharField(max_length=200)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    quantity = models.IntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100)], default=1
    )

    @property  # line_item.total_price()
    def total_price(self):
        return self.price * self.quantity

    def __str__(self):
        return self.description

# Defines the Note table
class Note(models.Model):
    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name="notes")
    text = models.TextField(max_length=200)
    date_added = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.text
