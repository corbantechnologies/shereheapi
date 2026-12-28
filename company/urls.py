from django.urls import path

from company.views import CompanyListCreateView, CompanyDetailView
from events.feature_views import PublicOrganizerView

app_name = "company"

urlpatterns = [
    path("", CompanyListCreateView.as_view(), name="company-list-create"),
    path("public/<str:company_code>/", PublicOrganizerView.as_view(), name="company-public"),
    path("<str:reference>/", CompanyDetailView.as_view(), name="company-detail"),
]
