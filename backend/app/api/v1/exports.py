"""Excel and PDF reports of a batch."""

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.api.deps import Paging, ReviewerUser, RowId, Services, ViewerUser
from app.schemas.common import Page
from app.schemas.export import ExportCreate, ExportOut

router = APIRouter(tags=["exports"])


@router.post("/batches/{batch_id}/exports", status_code=202)
def request_export(
    services: Services, current: ReviewerUser, batch_id: RowId, body: ExportCreate
) -> ExportOut:
    """Also on a closed batch. The export worker builds the file; the batch's event stream
    announces when it is ready or has failed.
    """
    return services.exports.request(current.actor, batch_id, body.format)


@router.get("/batches/{batch_id}/exports")
def list_exports(
    services: Services, _: ViewerUser, batch_id: RowId, paging: Paging
) -> Page[ExportOut]:
    """Newest first."""
    return services.exports.list_exports(batch_id, paging)


@router.get("/exports/{export_id}")
def get_export(services: Services, _: ViewerUser, export_id: RowId) -> ExportOut:
    return services.exports.get_export(export_id)


@router.get(
    "/exports/{export_id}/download",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                "application/pdf": {},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
            },
            "description": "The report as an attachment",
        }
    },
)
def download_export(services: Services, _: ViewerUser, export_id: RowId) -> FileResponse:
    file = services.exports.download(export_id)
    return FileResponse(
        file.path,
        media_type=file.media_type,
        headers={"Content-Disposition": f'attachment; filename="{file.filename}"'},
    )
