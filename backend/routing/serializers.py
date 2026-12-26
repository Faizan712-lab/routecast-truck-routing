from datetime import UTC
from math import isfinite

from rest_framework import serializers

from .services.sampler import haversine


class FiniteFloat(serializers.FloatField):
    def to_internal_value(self, data: object) -> float:
        value = super().to_internal_value(data)
        if isinstance(data, bool) or not isfinite(value):
            self.fail("invalid")
        return value


class PlaceSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=512)
    lat = FiniteFloat(min_value=-90, max_value=90)
    lng = FiniteFloat(min_value=-180, max_value=180)


class GeocodeSerializer(serializers.Serializer):
    q = serializers.CharField(max_length=256)


class AnalyzeRouteSerializer(serializers.Serializer):
    origin = PlaceSerializer()
    destination = PlaceSerializer()
    departure_time = serializers.DateTimeField(default_timezone=UTC)
    load_weight_lbs = FiniteFloat(min_value=0, max_value=120000)
    sample_interval_miles = serializers.ChoiceField(choices=(10, 25, 50))
    scenario = serializers.ChoiceField(choices=("live", "storm_demo"), default="live")

    def validate(self, attrs: dict) -> dict:
        a, b = attrs["origin"], attrs["destination"]
        if haversine([a["lng"], a["lat"]], [b["lng"], b["lat"]]) < 0.5:
            raise serializers.ValidationError(
                {
                    "destination": "Choose a destination at least 0.5 miles from the origin."
                }
            )
        if attrs["departure_time"].year >= 9999:
            raise serializers.ValidationError({"departure_time": "Date out of range."})
        return attrs
