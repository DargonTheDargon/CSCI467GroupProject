import csv
from decimal import Decimal

from dateutil import parser
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView as DjangoLoginView
from django.db import transaction
from django.db.models import CharField, Count, F, Q, Value
from django.db.models.functions import Concat, Lower
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from quote_system.tasks import sync_customer_database

from .forms import (
    AddAssociateForm,
    DiscountForm,
    EditAssociateForm,
    EditCommissionForm,
    LineItemForm,
    NoteForm,
    PriorityForm,
    PurchaseOrderForm,
    SanctionDiscountForm,
)
from .models import (
    MAX_DISCOUNT_PERCENT,
    Customer,
    PurchaseOrder,
    Quote,
    SalesAssociate,
    User,
    calculate_discount_amount,
    maximum_discount_amount,
)


class LoginView(DjangoLoginView):
    template_name = "login.html"


@login_required
def sanction_interface(request):
    # Recognize actions that need a quote to be selected
    actions = {
        "edit",
        "confirm_edit",
        "apply_discount",
        "choose_discount_type",
        "save_sanction_discount",
        "secret_notes",
        "view_secret_notes",
        "add_secret_note",
        "save_secret_note",
        "delete_secret_note",
        "confirm_delete_secret_note",
        "keep_secret_note",
        "sanction",
        "confirm_sanction",
    }
    # Remember the selected quote and show notes once after a redirect
    selection_session_key = "sanction_interface_selected_quote_id"
    notes_view_session_key = "sanction_notes_view_after_redirect"

    def build_sanction_interface_url(fragment=None):
        # Keep search and sort, drop the notes parameter, and optionally add an anchor
        query_parameters = request.GET.copy()
        query_parameters.pop("notes", None)
        url = reverse("sanction_interface")
        if query_parameters:
            url = f"{url}?{query_parameters.urlencode()}"
        if fragment:
            url = f"{url}#{fragment}"
        return url

    def redirect_to_secret_notes_view():
        # A one-time flag keeps an old URL from reopening the notes
        request.session[notes_view_session_key] = True
        return redirect(build_sanction_interface_url())

    # Use the supported ID sort options and default to ascending ID
    sort_order = {
        "id": "pk",
        "-id": "-pk",
        "priority": "priority",
        "-priority": "-priority",
    }.get(request.GET.get("sort"), "pk")
    # Handle selection separately so the page can scroll to that quote
    if request.method == "POST" and request.POST.get("action") == "toggle_quote":
        # Clicking the selected quote again clears it
        quote = get_object_or_404(
            Quote, pk=request.POST.get("quote_id"), status=Quote.Status.FINALIZED
        )
        # Clear the selection if this quote is already selected
        if str(request.session.get(selection_session_key)) == str(quote.pk):
            request.session.pop(selection_session_key, None)
            return redirect(build_sanction_interface_url())
        request.session[selection_session_key] = quote.pk
        return redirect(build_sanction_interface_url(fragment=f"quote-{quote.pk}"))

    # Only recognized quote actions can trigger the no-selection error
    action_submitted = (
        request.method == "POST" and request.POST.get("action") in actions
    )
    selected_quote_id = request.session.get(selection_session_key)
    selected_quote = (
        Quote.objects.select_related("customer")
        .filter(pk=selected_quote_id, status=Quote.Status.FINALIZED)
        .first()
        if selected_quote_id
        else None
    )
    # Clear the selection if the quote is no longer finalized
    if selected_quote_id and selected_quote is None:
        request.session.pop(selection_session_key, None)
        selected_quote_id = None
    # Show an error when a quote action has no selected quote
    show_no_quote_error = action_submitted and not selected_quote_id
    action = request.POST.get("action") if request.method == "POST" else None
    # Show the notes list after View or once after a save or delete
    show_notes_after_redirect = request.method == "GET" and request.session.pop(
        notes_view_session_key, False
    )
    show_secret_notes_view = bool(selected_quote) and (
        action == "view_secret_notes" or show_notes_after_redirect
    )
    show_add_secret_note = action == "add_secret_note" and bool(selected_quote)
    secret_note_form = NoteForm()
    # Save a valid note or keep the form open to show its errors
    if action == "save_secret_note" and selected_quote:
        secret_note_form = NoteForm(request.POST)
        if secret_note_form.is_valid():
            note = secret_note_form.save(commit=False)
            note.quote = selected_quote
            note.save()
            return redirect_to_secret_notes_view()
        else:
            show_add_secret_note = True
    pending_note = None
    show_delete_secret_note_confirmation = False
    # Only allow note actions on notes belonging to the selected quote
    if (
        action
        in {"delete_secret_note", "confirm_delete_secret_note", "keep_secret_note"}
        and selected_quote
    ):
        pending_note = get_object_or_404(
            selected_quote.notes, pk=request.POST.get("note_id")
        )
        # Ask for confirmation before deleting
        if action == "delete_secret_note":
            show_delete_secret_note_confirmation = True
        # Delete after confirmation or return to the list when kept
        elif action == "confirm_delete_secret_note":
            pending_note.delete()
            return redirect_to_secret_notes_view()
        else:
            return redirect_to_secret_notes_view()
    # Set which confirmation or popup the template should show
    show_edit_confirmation = (
        request.method == "POST"
        and request.POST.get("action") == "edit"
        and bool(selected_quote_id)
    )
    show_sanction_confirmation = (
        request.method == "POST"
        and request.POST.get("action") == "sanction"
        and bool(selected_quote_id)
    )
    show_secret_notes = action == "secret_notes" and bool(selected_quote)
    show_apply_discount = action in {
        "apply_discount",
        "choose_discount_type",
        "save_sanction_discount",
    } and bool(selected_quote)
    show_discount_amount_form = action in {
        "choose_discount_type",
        "save_sanction_discount",
    } and bool(selected_quote)
    selected_discount_type = None
    sanction_discount_form = (
        SanctionDiscountForm(quote=selected_quote) if selected_quote else None
    )
    # Check the discount type before showing the amount field
    if show_discount_amount_form:
        selected_discount_type = request.POST.get("discount_type")
        valid_discount_types = dict(Quote.DiscountType.choices)
        if selected_discount_type not in valid_discount_types:
            return HttpResponseBadRequest("Invalid discount type.")
        # Use the policy limit in the browser while form validation enforces it on submit
        if selected_discount_type == Quote.DiscountType.PERCENT:
            sanction_discount_form.fields["discount_amount"].widget.attrs["max"] = str(
                MAX_DISCOUNT_PERCENT
            )
    # Save a valid discount and update the quote total
    if action == "save_sanction_discount" and selected_quote:
        with transaction.atomic():
            selected_quote = Quote.objects.select_for_update().get(pk=selected_quote.pk)
            if (
                selected_quote.status != Quote.Status.FINALIZED
                or PurchaseOrder.objects.filter(quote=selected_quote).exists()
            ):
                return HttpResponseBadRequest(
                    "Discounts can only be applied to finalized quotes without purchase orders."
                )
            sanction_discount_form = SanctionDiscountForm(
                request.POST, quote=selected_quote
            )
            if selected_discount_type == Quote.DiscountType.PERCENT:
                sanction_discount_form.fields["discount_amount"].widget.attrs["max"] = (
                    str(MAX_DISCOUNT_PERCENT)
                )
            # Leave invalid submissions in the dialog so their errors can be shown
            if sanction_discount_form.is_valid():
                # Replace the sanction discount while preserving the original quote discount.
                selected_quote.sanction_discount_type = (
                    sanction_discount_form.cleaned_data["discount_type"]
                )
                selected_quote.sanction_discount_amount = (
                    sanction_discount_form.cleaned_data["discount_amount"]
                )
                selected_quote.final_price = selected_quote.total_price()
                selected_quote.save(
                    update_fields=[
                        "sanction_discount_type",
                        "sanction_discount_amount",
                        "final_price",
                    ]
                )
                return redirect(build_sanction_interface_url())
    # Open the quote editor after the user confirms
    if (
        request.method == "POST"
        and request.POST.get("action") == "confirm_edit"
        and selected_quote_id
    ):
        quote_url = reverse("quote_view", kwargs={"pk": selected_quote_id})
        return redirect(f"{quote_url}?source=sanction")
    # Sanction only a still-finalized quote and clear the selection
    if (
        request.method == "POST"
        and request.POST.get("action") == "confirm_sanction"
        and selected_quote_id
    ):
        Quote.objects.filter(
            pk=selected_quote_id, status=Quote.Status.FINALIZED
        ).update(status=Quote.Status.SANCTIONED)
        request.session.pop(selection_session_key, None)
        selected_quote_id = None
        selected_quote = None
    # Show only finalized quotes and apply search and sorting
    quotes = Quote.objects.filter(status=Quote.Status.FINALIZED).select_related(
        "customer"
    )
    search = request.GET.get("search")
    # Match the search term against customer, associate, or status
    if search:
        quotes = quotes.annotate(
            sales_associate_name=Concat(
                "sales_associate__user__first_name",
                Value(" "),
                "sales_associate__user__last_name",
                output_field=CharField(),
            )
        ).filter(
            Q(sales_associate_name__icontains=search)
            | Q(customer__name__icontains=search)
            | Q(status__icontains=search)
        )
    quotes = quotes.annotate(line_item_count=Count("line_items")).order_by(
        sort_order, "pk"
    )
    secret_notes = (
        selected_quote.notes.order_by("-date_added")
        if selected_quote and show_secret_notes_view
        else []
    )
    sanction_interface_url = build_sanction_interface_url()
    return render(
        request,
        "sanction_interface.html",
        {
            "show_no_quote_error": show_no_quote_error,
            "show_edit_confirmation": show_edit_confirmation,
            "show_sanction_confirmation": show_sanction_confirmation,
            "show_secret_notes": show_secret_notes,
            "show_secret_notes_view": show_secret_notes_view,
            "show_add_secret_note": show_add_secret_note,
            "show_delete_secret_note_confirmation": show_delete_secret_note_confirmation,
            "pending_note": pending_note,
            "secret_note_form": secret_note_form,
            "selected_quote": selected_quote,
            "selected_quote_id": selected_quote_id,
            "secret_notes": secret_notes,
            "show_apply_discount": show_apply_discount,
            "show_discount_amount_form": show_discount_amount_form,
            "selected_discount_type": selected_discount_type,
            "sanction_discount_form": sanction_discount_form,
            "quotes": quotes,
            "sanction_interface_url": sanction_interface_url,
        },
    )


# list sanctioned quotes so they can be ordered
@login_required
def order_interface(request):
    # Use the same sort options as the Sanction Interface and default to ascending ID
    sort_order = {
        "id": "pk",
        "-id": "-pk",
        "priority": "priority",
        "-priority": "-priority",
    }.get(request.GET.get("sort"), "pk")
    quotes = Quote.objects.filter(status=Quote.Status.SANCTIONED).select_related(
        "customer"
    )
    search = request.GET.get("search")
    # Match the search term against customer, associate, or status
    if search:
        quotes = quotes.annotate(
            sales_associate_name=Concat(
                "sales_associate__user__first_name",
                Value(" "),
                "sales_associate__user__last_name",
                output_field=CharField(),
            )
        ).filter(
            Q(sales_associate_name__icontains=search)
            | Q(customer__name__icontains=search)
            | Q(status__icontains=search)
        )
    quotes = quotes.annotate(line_item_count=Count("line_items")).order_by(
        sort_order, "pk"
    )
    return render(request, "order_interface.html", {"quotes": quotes})


# list ordered quotes so they can be printed
@login_required
def purchase_orders(request):
    # Use the same sort options as the Sanction Interface and default to ascending ID
    sort_order = {
        "id": "pk",
        "-id": "-pk",
        "priority": "priority",
        "-priority": "-priority",
    }.get(request.GET.get("sort"), "pk")
    quotes = Quote.objects.filter(status=Quote.Status.ORDERED).select_related(
        "customer", "purchaseorder"
    )
    search = request.GET.get("search")
    # Match the search term against customer, associate, or status
    if search:
        quotes = quotes.annotate(
            sales_associate_name=Concat(
                "sales_associate__user__first_name",
                Value(" "),
                "sales_associate__user__last_name",
                output_field=CharField(),
            )
        ).filter(
            Q(sales_associate_name__icontains=search)
            | Q(customer__name__icontains=search)
            | Q(status__icontains=search)
        )
    quotes = quotes.annotate(line_item_count=Count("line_items")).order_by(
        sort_order, "pk"
    )
    return render(request, "purchase_orders.html", {"quotes": quotes})


# shared pricing summary used by the purchase order and printable quote pages
# the quote and sanction discounts are combined into one discount
def quote_pricing_context(quote):
    subtotal = quote.subtotal_price()
    quoted_price = quote.total_price()
    quote_discount_total = subtotal - quoted_price
    quote_discount_percent = Decimal("0.00")
    if subtotal:
        quote_discount_percent = (
            quote_discount_total * Decimal(100) / subtotal
        ).quantize(Decimal("0.01"))
    return {
        "quote": quote,
        "line_items": quote.line_items.all(),
        "subtotal": subtotal,
        "quote_discount_total": quote_discount_total,
        "quote_discount_percent": quote_discount_percent,
        "quoted_price": quoted_price,
    }


# show details and create a purchase order for the selected quote
@login_required
def create_purchase_order(request, pk):
    quote = get_object_or_404(
        Quote.objects.select_related("customer", "sales_associate__user"), pk=pk
    )
    purchase_order = PurchaseOrder.objects.filter(quote=quote).first()
    context = quote_pricing_context(quote)
    context["purchase_order"] = purchase_order
    quoted_price = context["quoted_price"]
    if purchase_order:
        context["final_discount_total"] = quoted_price - purchase_order.final_price
    elif quote.status == Quote.Status.SANCTIONED:
        form = PurchaseOrderForm(request.POST or None, quote=quote)
        if request.method == "POST" and form.is_valid():
            with transaction.atomic():
                # lock the quote so a double submit can't create two purchase orders
                quote = (
                    Quote.objects.select_for_update()
                    .select_related("customer", "sales_associate")
                    .get(pk=quote.pk)
                )
                if (
                    quote.status != Quote.Status.SANCTIONED
                    or PurchaseOrder.objects.filter(quote=quote).exists()
                ):
                    return redirect("create_purchase_order", pk=quote.pk)

                # Recheck the cap using the locked quote in case its pricing changed
                subtotal = quote.subtotal_price()
                quoted_price = quote.total_price()
                quote_discount = subtotal - quoted_price
                purchase_order_discount = calculate_discount_amount(
                    form.cleaned_data["discount_type"],
                    form.cleaned_data["discount_amount"],
                    subtotal,
                )
                combined_discount = quote_discount + purchase_order_discount
                if combined_discount > maximum_discount_amount(subtotal):
                    form.add_error(
                        "discount_amount",
                        f"Combined discounts cannot exceed "
                        f"{MAX_DISCOUNT_PERCENT}% of the original quote subtotal.",
                    )
                    context.update(
                        {
                            "quote": quote,
                            "subtotal": subtotal,
                            "quote_discount_total": quote_discount,
                            "quote_discount_percent": (
                                quote_discount * Decimal(100) / subtotal
                            ).quantize(Decimal("0.01"))
                            if subtotal
                            else Decimal("0.00"),
                            "quoted_price": quoted_price,
                            "form": form,
                        }
                    )
                    return render(request, "create_purchase_order.html", context)

                purchase_order = form.save(commit=False)
                purchase_order.quote = quote
                # Percent final discounts use the original subtotal; flat discounts remain dollar amounts.
                purchase_order.final_price = max(
                    quoted_price - purchase_order_discount,
                    Decimal("0.00"),
                )
                # external processing system returns processing date and the associate's commission rate.
                processing_date, commission_rate = process_purchase_order(
                    purchase_order
                )
                purchase_order.processing_date = processing_date
                purchase_order.commission_amount = (
                    purchase_order.final_price * commission_rate / Decimal(100)
                ).quantize(Decimal("0.01"))
                purchase_order.save()

                SalesAssociate.objects.filter(pk=quote.sales_associate.pk).update(
                    accumulated_commission=F("accumulated_commission")
                    + purchase_order.commission_amount
                )
                quote.status = Quote.Status.ORDERED
                quote.save(update_fields=["status"])

            # success message (no email actually sent)
            messages.success(
                request,
                f"The order was placed on {date_format(timezone.localdate(processing_date), 'F j, Y')}.",
            )
            return redirect("create_purchase_order", pk=quote.pk)
        context["form"] = form
    return render(request, "create_purchase_order.html", context)


# printable quote
@login_required
def print_quote(request, pk):
    quote = get_object_or_404(Quote.objects.select_related("customer"), pk=pk)
    # only quotes that have been converted to purchase orders can be printed
    purchase_order = get_object_or_404(PurchaseOrder, quote=quote)
    context = quote_pricing_context(quote)
    context["purchase_order"] = purchase_order
    context["final_discount_total"] = (
        context["quoted_price"] - purchase_order.final_price
    )
    context["printed_on"] = timezone.localdate()
    return render(request, "print_quote.html", context)


# return processing date and commission rate for a purchase order
def process_purchase_order(purchase_order):
    return timezone.now(), purchase_order.quote.sales_associate.commission_rate


def is_admin(user):  # checks if the user is an admin
    return user.role == "admin"


@login_required
@user_passes_test(
    is_admin
)  # checks if the user is an admin before allowing access to the view
def associates(
    request,
):  # renders the associates page and allows sorting of the sales associates based on the query parameters
    sort_options = {
        "first_name": Lower("user__first_name"),
        "last_name": Lower("user__last_name"),
        "-first_name": Lower("user__first_name").desc(),
        "-last_name": Lower("user__last_name").desc(),
        "accumulated_commission": ("accumulated_commission"),
        "-accumulated_commission": ("-accumulated_commission"),
    }
    sort = request.GET.get("sort")
    ordering = sort_options.get(
        sort, Lower("user__first_name")
    )  # Default ordering by first name

    sales_associates = SalesAssociate.objects.select_related("user").order_by(
        ordering, "user__last_name"
    )  # Secondary ordering by last name
    return render(
        request, "associates.html", {"sales_associates": sales_associates}
    )  # renders the associates page with the sorted sales associates queryset


@login_required
@user_passes_test(is_admin)
def add_associate(
    request,
):  # view to add a new sales associate. Only accessible by admin users.
    if (
        request.method == "POST"
    ):  # If the request method is POST, it means the form has been submitted. We need to process the form data.
        form = AddAssociateForm(
            request.POST
        )  # Create an instance of the AddAssociateForm with the submitted data.
        if form.is_valid():
            with transaction.atomic():  # Use a transaction to ensure that both the User and SalesAssociate are created together. If one fails, both will be rolled back.
                user = form.save(commit=False)
                user.role = "sales_associate"  # Set the role to 'sales_associate'
                user.save()
                SalesAssociate.objects.create(
                    user=user, accumulated_commission=0
                )  # Create a SalesAssociate instance for the new user
            return redirect("associates")
    else:
        form = AddAssociateForm()  # If the request method is GET, create an empty form instance to be rendered in the template.
    return render(request, "add_associate.html", {"form": form})


@login_required
@user_passes_test(is_admin)
def edit_associate(
    request, pk
):  # view to edit an existing sales associate. Only accessible by admin users.
    associate = get_object_or_404(SalesAssociate, pk=pk)
    if request.method == "POST":
        form = EditAssociateForm(request.POST, instance=associate.user)
        commission_form = EditCommissionForm(request.POST, instance=associate)
        if form.is_valid() and commission_form.is_valid():
            form.save()
            commission_form.save()
            return redirect("associates")
    else:
        form = EditAssociateForm(instance=associate.user)
        commission_form = EditCommissionForm(instance=associate)
    return render(
        request,
        "edit_associate.html",
        {"form": form, "associate": associate, "commission_form": commission_form},
    )


@login_required
@require_POST
@user_passes_test(is_admin)
def delete_associate(
    request: HttpRequest, pk
):  # view to delete an existing sales associate. Only accessible by admin users.
    associate = get_object_or_404(SalesAssociate, pk=pk)
    if associate.user == request.user:
        return HttpResponseBadRequest("Cannot delete yourself!")
    associate.delete()
    return redirect("associates")


# Class-based view for displaying the quote list
class QuoteListView(LoginRequiredMixin, ListView):
    template_name = "quote_list.html"

    #Redefine get_queryset from default (which just gets all records) to control what specifically we want to see
    def get_queryset(self):
        queryset = Quote.objects.annotate(
            sales_associate_name=Concat(  # Concatenate the first and last name of the sales associate into one string
                "sales_associate__user__first_name",
                Value(" "),
                "sales_associate__user__last_name",
                output_field=CharField(),
            )
        )

        queryset = self.sort_queryset(queryset)
        queryset = self.filter_queryset(queryset)

        if (
            self.request.user.role == User.Role.SALES_ASSOCIATE
        ):  # Filter the list of quotes to only those created by the logged in sales associate
            queryset = queryset.filter(sales_associate__user=self.request.user)

        return queryset

    def sort_queryset(self, queryset):
        # Extract sort case from get request and use order_by function for ascending/descending functionality
        sort = self.request.GET.get("sort")

        #Django default order_by() function uses a '-' to indicate sorting in descending order queryset
        #Listen to the GET request to see if the sort value leads with a dash or not, and then sort the queryset
        if sort:
            if sort == "status":
                queryset = queryset.order_by("status")
            elif sort == "-status":
                queryset = queryset.order_by("-status")
            elif sort == "date_created":
                queryset = queryset.order_by("created_date")
            elif sort == "-date_created":
                queryset = queryset.order_by("-created_date")
            elif sort == "sales_associate":
                queryset = queryset.order_by("sales_associate_name")
            elif sort == "-sales_associate":
                queryset = queryset.order_by("-sales_associate_name")
            elif sort == "priority":
                queryset = queryset.order_by("priority", "id")
            elif sort == "-priority":
                queryset = queryset.order_by("-priority", "id")

        return queryset

    def filter_queryset(self, queryset):
        search = self.request.GET.get("search")
        if search:
            try:  # Try and parse a string that matches one of the parsing conditions for something that resembles a date (e.g. dec 1, 12-1, 12/1)
                date_search = parser.parse(search)
            except BaseException:
                date_search = None  # If the parser cannot parse a valid date from the search term, do nothing

            # gather the labels of the priority levels in the Priority class of the quote model, since the Model stores each priority as an Integer, so it can be searched
            priority_list = []
            for priority in Quote.Priority:
                if search.casefold() in priority.label.casefold():
                    priority_list.append(priority.value)

            query_filter = (  # Filter the quote query set to the results that contain the search term.
                Q(sales_associate_name__icontains=search)
                | Q(customer__name__icontains=search)
                | Q(status__icontains=search)
                | Q(created_date__icontains=search)
                | Q(priority__in=priority_list)
            )

            if date_search:  # If there's a valid date that was searched, add that search term to the query, else just return a non-date filtered query
                query_filter = query_filter | Q(created_date__date=date_search)

            queryset = queryset.filter(query_filter)
        return queryset

    def get_context_data(
        self, **kwargs
    ):  # A custom context to force load all of the customer, sales associate, and priority data for quotes.
        context = super().get_context_data(**kwargs)
        context["customers"] = Customer.objects.all()
        context["sales_associates"] = SalesAssociate.objects.all()
        context["priority_choices"] = Quote.Priority.choices
        return context

    #Redefine get function to add extra functions on a GET request (syncing database and listening for export request)
    def get(self, request, *args, **kwargs): 
        sync_customer_database.enqueue() #queue a task to sync the legacy customer database to local database

        if request.GET.get("format") == "csv": #Check for format value to show up in the GET request and call the export_csv function
            return self.export_csv(request)
        else:
            return super().get(request, *args, **kwargs) #If no request is made to format the quote list to a CSV, then just return the page as normal

    #Redefine post function to listen for more post request events
    def post(self, request, *args, **kwargs):
        if "add_quote" in request.POST:
            sales_associate_data = request.POST.get("sales-associate")
            customer_data = request.POST.get("customer")

            try:
                priority = int(request.POST.get("priority"))
                priority = Quote.Priority(priority)
            except TypeError, ValueError:
                priority = (
                    Quote.Priority.NORMAL
                )  # Default to NORMAL if the value is not valid

            quote = Quote(
                sales_associate_id=sales_associate_data,
                customer_id=customer_data,
                priority=priority,
            )
            quote.save()
            return redirect("quote_view", pk=quote.pk)

        return redirect("quote_list")

    #Export queryset to CSV
    def export_csv(self, request):
        filename = "quote_export_list.csv"
        queryset = self.get_queryset() #Use the current queryset as the list of quotes to export
        response = HttpResponse( #Tell the browser to start a download for a csv file
            content_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
        writer = csv.writer(response)
        writer.writerow(["ID", "Customer", "Sales Associate", "Status", "Date", "Cost"])
        for row in queryset:
            writer.writerow(
                [
                    row.id,
                    row.customer.name,
                    row.sales_associate_name,
                    row.status,
                    row.created_date,
                    row.total_price(),
                ]
            )
        return response

#Class based view for displaying an individual quote
class QuoteView(DetailView):
    template_name = "quote_view.html"

    def get_queryset(self):
        quote_id = self.kwargs.get("pk")
        return Quote.objects.filter(pk=quote_id)

    # Load the forms from forms.py into the session
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("line_item_form", LineItemForm())
        context.setdefault("note_form", NoteForm())
        context.setdefault("discount_form", DiscountForm())
        context.setdefault("priority_form", PriorityForm(instance=self.object))
        context["discount_type"] = Quote.DiscountType.choices
        context["from_sanction_interface"] = (
            self.request.GET.get("source") == "sanction"
        )
        return context

    #Redefine post method to listen to extra POST events by the template
    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        quote = self.object

        #Create form objects that listen to the post request and fill in each form's data, if it matches
        line_item_form = LineItemForm(request.POST)
        note_form = NoteForm(request.POST)
        discount_form = DiscountForm(request.POST, instance=quote)
        priority_form = PriorityForm(request.POST, instance=quote)

        line_item_id = request.POST.get("delete_line_item") #Named line_item_id because the template returns the line item id in the POST value

        #Delete a line item
        if line_item_id:
            with transaction.atomic():
                quote = Quote.objects.select_for_update().get(pk=quote.pk)
                if (
                    quote.status == Quote.Status.ORDERED
                    or PurchaseOrder.objects.filter(quote=quote).exists()
                ):
                    return HttpResponseBadRequest(
                        "Line items cannot be changed after a purchase order has been created."
                    )
                line_item = get_object_or_404(quote.line_items, pk=line_item_id)
                line_item.delete()
                quote.recalculate_final_price()
            return redirect("quote_view", pk=quote.pk)

        #Listen for a post request to add a line item
        if "add_line_item" in request.POST:
            if line_item_form.is_valid():
                with transaction.atomic():
                    quote = Quote.objects.select_for_update().get(pk=quote.pk)
                    if (
                        quote.status == Quote.Status.ORDERED
                        or PurchaseOrder.objects.filter(quote=quote).exists()
                    ):
                        return HttpResponseBadRequest(
                            "Line items cannot be changed after a purchase order has been created."
                        )
                    line_item = line_item_form.save(commit=False) #Create line item before adding it to database
                    line_item.quote = quote #attach line item to the quote
                    line_item.save() #add Line item to the database
                    quote.recalculate_final_price()
                return redirect("quote_view", pk=quote.pk)
            return self.render_to_response(self.get_context_data(line_item_form=line_item_form))

        #Check if a post request is sending back information to add a note
        elif "add_note" in request.POST:
            if note_form.is_valid():
                note = note_form.save(commit=False) #Create note before saving it to the database
                note.quote = quote #Attach note to the given quote
                note.save() #Save note to database
                return redirect("quote_view", pk=quote.pk)
            return self.render_to_response(self.get_context_data(note_form=note_form))

        #Check if a post request is sending back information to add a discount
        elif "add_discount" in request.POST:
            if discount_form.is_valid():
                discount_form.save()
                quote.recalculate_final_price()
                return redirect("quote_view", pk=quote.pk)
            return self.render_to_response(
                self.get_context_data(discount_form=discount_form)
            )

        #Set the priority of a quote
        elif "add_priority" in request.POST:
            if priority_form.is_valid():
                priority_form.save()
                return redirect("quote_view", pk=quote.pk)
            return self.render_to_response(
                self.get_context_data(priority_form=priority_form)
            )

        #Finalize the quote
        elif "finalize" in request.POST:
            if quote.status == "draft":
                quote.status = "finalized"
                quote.final_price = quote.total_price() #Calculate the final price of a quote after discount and fill the final_price column in the quote table
                quote.save()
                return redirect("quote_view", pk=quote.pk)

        #Revert a quote back to a draft
        elif "unfinalize" in request.POST:
            if quote.status == "finalized":
                quote.status = "draft"
                quote.save()
                return redirect("quote_view", pk=quote.pk)
