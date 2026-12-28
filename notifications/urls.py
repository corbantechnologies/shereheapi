from django.urls import path

from notifications import views

app_name = "notifications"

urlpatterns = [
    path("deliveries/", views.AdminDeliveriesView.as_view(), name="deliveries"),
    path("deliveries/<str:reference>/whatsapp/", views.AdminDeliveryWhatsAppView.as_view(), name="delivery-whatsapp"),
    path("deliveries/<str:reference>/resend/", views.AdminDeliveryResendView.as_view(), name="delivery-resend"),
]
