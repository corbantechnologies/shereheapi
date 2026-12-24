from django.urls import path
from mpesa.views import MpesaPaymentCreateView, MpesaCallbackView

app_name = "mpesa"

urlpatterns = [
    path("pay/", MpesaPaymentCreateView.as_view(), name="payment"),
    # The callback path carries MPESA_CALLBACK_SECRET. The old open path is gone.
    path("callback/<str:secret>/", MpesaCallbackView.as_view(), name="callback"),
]
