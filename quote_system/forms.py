from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import LineItem, Note, Quote, User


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

class AddAssociateForm(UserCreationForm): # Add Associate Form
    class Meta(UserCreationForm.Meta):
        model = User # Use the custom User model
        fields = ['first_name', 'last_name', 'email', 'username'] # Fields for the form

class EditAssociateForm(forms.ModelForm): # Edit Associate Form
    class Meta:
        model = User # Use the custom User model
        fields = ['first_name', 'last_name', 'email', 'username'] # Fields for the form