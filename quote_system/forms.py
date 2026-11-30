from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import (
    MAX_DISCOUNT_PERCENT,
    LineItem,
    Note,
    PurchaseOrder,
    Quote,
    User,
    calculate_combined_discount,
    maximum_discount_amount,
)


class LineItemForm(forms.ModelForm):
    class Meta:
        model = LineItem
        fields = ['description','quantity','price']

class NoteForm(forms.ModelForm):
    class Meta:
        model = Note
        fields = ['text']
        error_messages = {'text': {'required': 'Please Fill Out This Field.'}}

class DiscountForm(forms.ModelForm):
    class Meta:
        model = Quote
        fields = ['discount_type','discount_amount']
        widgets = {
            'discount_type':forms.RadioSelect()
        }

    def clean(self):
        # Read the discount values after field validation
        cleaned_data = super().clean()
        discount_type = cleaned_data.get('discount_type')
        discount_amount = cleaned_data.get('discount_amount')
        if discount_amount is not None:
            # A negative discount would increase the quote price
            if discount_amount < 0:
                self.add_error('discount_amount', 'The discount cannot be negative.')
            # A percentage discount cannot exceed the configured maximum
            elif (
                discount_type == Quote.DiscountType.PERCENT
                and discount_amount > MAX_DISCOUNT_PERCENT
            ):
                self.add_error(
                    'discount_amount',
                    f'A percentage discount cannot be more than {MAX_DISCOUNT_PERCENT}%.',
                )
            elif discount_type in dict(Quote.DiscountType.choices):
                # Keep the recorded pricing unchanged once an order exists
                if self.instance.pk and (
                    self.instance.status == Quote.Status.ORDERED
                    or PurchaseOrder.objects.filter(quote=self.instance).exists()
                ):
                    self.add_error(
                        None,
                        'Discounts cannot be changed after a purchase order has been created.',
                    )
                else:
                    subtotal = self.instance.subtotal_price()
                    # Check the proposed quote discount against the original subtotal
                    combined_discount = calculate_combined_discount(
                        subtotal, discount_type, discount_amount
                    )
                    if combined_discount > maximum_discount_amount(subtotal):
                        self.add_error(
                            'discount_amount',
                            f'Combined discounts cannot exceed '
                            f'{MAX_DISCOUNT_PERCENT}% of the original quote subtotal.',
                        )
        return cleaned_data

class PurchaseOrderForm(forms.ModelForm):
    def __init__(self, *args, quote, **kwargs):
        # Include the quote's subtotal and discount when checking the PO amount
        self.quote = quote
        super().__init__(*args, **kwargs)

    class Meta:
        model = PurchaseOrder
        fields = ['discount_type', 'discount_amount']
        labels = {
            'discount_type': 'Final Discount Type',
            'discount_amount': 'Final Discount',
        }
    # Check the PO discount against the unused portion of the quote's discount limit
    def clean(self):
        cleaned_data = super().clean()
        discount_type = cleaned_data.get('discount_type')
        discount_amount = cleaned_data.get('discount_amount')
        if discount_amount is not None:
            if discount_amount < 0:
                self.add_error('discount_amount', 'The discount cannot be negative.')
            elif (
                discount_type == Quote.DiscountType.PERCENT
                and discount_amount > MAX_DISCOUNT_PERCENT
            ):
                self.add_error(
                    'discount_amount',
                    f'A percentage discount cannot be more than {MAX_DISCOUNT_PERCENT}%.',
                )
            elif discount_type in dict(Quote.DiscountType.choices):
                subtotal = self.quote.subtotal_price()
                # Compare the quote and PO discounts in dollars, not by adding their rates
                combined_discount = calculate_combined_discount(
                    subtotal,
                    self.quote.discount_type,
                    self.quote.discount_amount,
                    discount_type,
                    discount_amount,
                )
                if combined_discount > maximum_discount_amount(subtotal):
                    self.add_error(
                        'discount_amount',
                        f'Combined discounts cannot exceed '
                        f'{MAX_DISCOUNT_PERCENT}% of the original quote subtotal.',
                    )
        return cleaned_data

class AddAssociateForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ['first_name', 'last_name', 'email', 'username']

class EditAssociateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'username']