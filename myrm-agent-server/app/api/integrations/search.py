from fastapi import APIRouter, Query, status
from fastapi.responses import JSONResponse
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig
from pydantic import BaseModel, Field

from app.core.integrations.search_catalog.registry import SearchProviderCatalogRegistry
from app.core.utils.errors import StandardHTTPException, external_service_error, validation_error
from app.core.utils.response_utils import success_response
from app.schemas.responses import BusinessCode, StandardSuccessResponse
from app.services.integrations.search_verify import ProbeVerdict, invalidate_search_verify_cache, probe_search_config

router = APIRouter()


class SearchEngineVerifyRequest(BaseModel):
    """Search provider verification request."""

    search_service: str = Field(..., description="Provider slug")
    num_results: int = Field(default=1, description="Number of results")
    api_key: str | None = Field(None, description="API key")
    api_base: str | None = Field(None, description="API base URL (SearXNG)")
    query: str | None = Field(None, description="Optional probe query")


class SearchVerifyData(BaseModel):
    """Search verification response payload."""

    service_type: str = Field(..., description="Provider slug")
    results_count: int = Field(default=1, description="Result count from probe")


@router.get("/providers", response_model=StandardSuccessResponse)
async def list_search_providers(
    is_local: bool = Query(default=True, alias="isLocal", description="Local/Tauri vs cloud sandbox"),
) -> JSONResponse:
    """Return search provider manifest entries for Settings UI, keyed the way the Settings client reads them."""
    registry = SearchProviderCatalogRegistry.get_instance()
    entries = registry.list_for_deploy_mode(is_local=is_local)
    payload = [entry.model_dump(by_alias=True, mode="json") for entry in entries]
    return success_response(data={"providers": payload, "maxChainSize": registry.max_chain_size()})


@router.post("/verify", response_model=StandardSuccessResponse)
async def verify_search_engine(request: SearchEngineVerifyRequest) -> JSONResponse:
    """Verify a search provider configuration with a live probe."""
    registry = SearchProviderCatalogRegistry.get_instance()
    if not registry.is_selectable_slug(request.search_service):
        raise validation_error(f"Unknown or unavailable search provider: {request.search_service}")

    entry = registry.get_by_slug(request.search_service)
    if entry is None:
        raise validation_error(f"Unknown search provider: {request.search_service}")

    if entry.requires_api_base and not request.api_base:
        raise validation_error("api_base is required for this search provider")
    if entry.requires_api_key and not request.api_key:
        raise validation_error(f"API key is required when using {request.search_service}")

    cfg = SearchServiceConfig(
        search_service=request.search_service,
        api_key=request.api_key,
        api_base=request.api_base,
    )
    verdict = await probe_search_config(cfg, query=request.query)
    if verdict is ProbeVerdict.CREDENTIALS_REJECTED:
        # Its own code: waiting or retrying changes nothing, so Settings tells the user to check the key and not that the
        # provider is down. The status stays 502, so a client that only reads the status still treats it as an upstream
        # failure and lets the configuration be saved as before.
        raise StandardHTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            business_code=BusinessCode.SEARCH_CREDENTIALS_REJECTED,
            message="Search provider rejected the credentials",
        )
    if verdict is not ProbeVerdict.AVAILABLE:
        raise external_service_error("Search service", "Search probe returned no results")
    invalidate_search_verify_cache()
    data = SearchVerifyData(service_type=request.search_service, results_count=1)
    return success_response(data=data.model_dump())
