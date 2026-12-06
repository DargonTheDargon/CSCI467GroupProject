from django.contrib.auth.views import LogoutView
from django.urls import path
from django.views.generic import RedirectView

from . import views

#Define the specific url to each page, name="example" is a shorthand name for redirect purposes
urlpatterns = [
    path(
        "",
        RedirectView.as_view(pattern_name="quote_list", permanent=False),
        name="home",
    ),
    path("accounts/login/", views.LoginView.as_view(), name="login"),
    path("accounts/logout", LogoutView.as_view(), name="logout"),
    path("quotes/", views.QuoteListView.as_view(), name="quote_list"),
    path("quotes/view/<int:pk>/", views.QuoteView.as_view(), name="quote_view"),
    path("sanction-interface/", views.sanction_interface, name="sanction_interface"),
    path("order-interface/", views.order_interface, name="order_interface"),
    path("purchase-orders/", views.purchase_orders, name="purchase_orders"),
    path(
        "order-interface/create/<int:pk>/",
        views.create_purchase_order,
        name="create_purchase_order",
    ),
    path("purchase-orders/print/<int:pk>/", views.print_quote, name="print_quote"),
    path("associates/", views.associates, name="associates"),
    path("add-associate/", views.add_associate, name="add_associate"),
    path("edit-associate/<int:pk>/", views.edit_associate, name="edit_associate"),
    path("delete-associate/<int:pk>/", views.delete_associate, name="delete_associate"),
]
