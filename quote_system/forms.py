from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import LineItem, Note, PurchaseOrder, Quote, User, SalesAssociate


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
            # A percentage discount cannot exceed the full amount
            elif discount_type == Quote.DiscountType.PERCENT and discount_amount > 100:
                self.add_error('discount_amount', 'A percentage discount cannot be more than 100%.')
        return cleaned_data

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
    def clean(self):
        cleaned_data = super().clean()
        discount_type = cleaned_data.get('discount_type')
        discount_amount = cleaned_data.get('discount_amount')
        if discount_amount is not None:
            if discount_amount < 0:
                self.add_error('discount_amount', 'The discount cannot be negative.')
            elif discount_type == Quote.DiscountType.PERCENT and discount_amount > 100:
                self.add_error('discount_amount', 'A percentage discount cannot be more than 100%.')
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
