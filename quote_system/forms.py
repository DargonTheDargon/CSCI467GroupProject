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
    calculate_discount_amount,
    maximum_discount_amount,
    SalesAssociate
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
                    # Check the updated quote discount and all later stages against the cap
                    combined_discount = calculate_combined_discount(
                        subtotal,
                        self.instance.discount_stages(
                            (discount_type, discount_amount)
                        ),
                    )
                    if combined_discount > maximum_discount_amount(subtotal):
                        self.add_error(
                            'discount_amount',
                            f'Combined discounts cannot exceed '
                            f'{MAX_DISCOUNT_PERCENT}% of the original quote subtotal.',
                        )
        return cleaned_data

# Priority form for selecting the priority of a quote

class PriorityForm(forms.ModelForm):
    class Meta:
        model = Quote
        fields = ['priority']
        widgets = {
            'priority':forms.RadioSelect()}

class PurchaseOrderForm(forms.ModelForm):
    class Meta:
        model = PurchaseOrder
        fields = ['discount_type', 'discount_amount']
        labels = {
            'discount_type': 'Final Discount Type',
            'discount_amount': 'Final Discount',
        }
    # validate that the discount is not negative and that a percentage discount is not more than 100%

class SanctionDiscountForm(forms.Form):
    discount_type = forms.ChoiceField(
        choices=Quote.DiscountType.choices,
        widget=forms.RadioSelect(),
    )
    discount_amount = forms.DecimalField(max_digits=10, decimal_places=2)

    def __init__(self, *args, quote, **kwargs):
        self.quote = quote
        super().__init__(*args, **kwargs)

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
                # Validate the new sanction amount in place of the previously saved one.
                combined_discount = calculate_combined_discount(
                    subtotal,
                    self.quote.discount_stages(
                        sanction_discount=(discount_type, discount_amount)
                    ),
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
                # Check the final discount against the original subtotal and earlier stages.
                quote_discount = calculate_combined_discount(
                    subtotal, self.quote.discount_stages()
                )
                purchase_order_discount = calculate_discount_amount(
                    discount_type, discount_amount, subtotal
                )
                combined_discount = quote_discount + purchase_order_discount
                if combined_discount > maximum_discount_amount(subtotal):
                    self.add_error(
                        'discount_amount',
                        f'Combined discounts cannot exceed '
                        f'{MAX_DISCOUNT_PERCENT}% of the original quote subtotal.',
                    )
        return cleaned_data

class AddAssociateForm(UserCreationForm): # Add Associate Form
    class Meta(UserCreationForm.Meta):
        model = User # Use the custom User model
        fields = ['first_name', 'last_name', 'email', 'username'] # Fields for the form

class EditAssociateForm(forms.ModelForm): # Edit Associate Form
    class Meta:
        model = User # Use the custom User model
        fields = ['first_name', 'last_name', 'email', 'username'] # Fields for the form

class EditCommissionForm(forms.ModelForm):
    class Meta:
        model = SalesAssociate
        fields = ['commission_rate']
        labels = {'commission_rate': 'Commission Rate (%)'}

    def clean_commission_rate(self):
        rate = self.cleaned_data['commission_rate']
        if rate < 0:
            raise forms.ValidationError('The Commission rate cannot be negative.')
        if rate > 100:
            raise forms.ValidationError('The Commission rate cannot be more than 100%')
        return rate
