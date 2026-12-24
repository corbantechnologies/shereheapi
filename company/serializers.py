from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from company.models import Company
from company.utils import send_company_created_email
from events.serializers import EventSerializer


class CompanySerializer(serializers.ModelSerializer):
    manager = serializers.CharField(source="manager.username", read_only=True)
    logo = serializers.ImageField(required=False, use_url=True)
    banner = serializers.ImageField(required=False, use_url=True)
    name = serializers.CharField(
        validators=[UniqueValidator(queryset=Company.objects.all())]
    )
    company_events = EventSerializer(many=True, read_only=True)

    class Meta:
        model = Company
        fields = [
            "name",
            "manager",
            "company_code",
            "logo",
            "banner",
            "country",
            "city",
            "address",
            "phone",
            "email",
            "website",
            "created_at",
            "updated_at",
            "reference",
            "company_events",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        is_owner = bool(
            user
            and user.is_authenticated
            and (user.is_superuser or instance.manager_id == user.pk)
        )
        if not is_owner:
            # The public only sees published events, and no contact details beyond the profile.
            data["company_events"] = [
                e for e in data.get("company_events", []) if e.get("is_published")
            ]
        return data

    def create(self, validated_data):
        company = super().create(validated_data)
        send_company_created_email(company.manager, company)
        return company
