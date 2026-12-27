from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from .serializers import AnalyzeRouteSerializer, GeocodeSerializer
from .services import analysis, geocoding
from .services.directions import NoDrivingRouteError
from .services.providers import ProviderError


@api_view(["GET"])
def health(request: Request) -> Response:
    return Response({"status": "ok"})


@api_view(["GET"])
def geocode(request: Request) -> Response:
    serializer = GeocodeSerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    try:
        return Response(geocoding.geocode(serializer.validated_data["q"]))
    except ProviderError as exc:
        return Response({"detail": str(exc)}, status=exc.status)


@api_view(["POST"])
def analyze(request: Request) -> Response:
    serializer = AnalyzeRouteSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        return Response(analysis.analyze_routes(**serializer.validated_data))
    except NoDrivingRouteError as exc:
        return Response({"detail": str(exc)}, status=422)
    except ProviderError as exc:
        return Response({"detail": str(exc)}, status=exc.status)
