"""Public static serving constrained to canonical in-root asset paths."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException


def _decode_path_variants(value: str) -> tuple[str, ...] | None:
    variants = [value]
    for _ in range(32):
        decoded = unquote(variants[-1])
        if decoded == variants[-1]:
            return tuple(variants)
        variants.append(decoded)
    return None


class PublicStaticFiles(StaticFiles):
    """Reject path tricks and symlink resolution outside the static asset roots."""

    async def get_response(self, path: str, scope):
        raw_value = scope.get("raw_path", b"")
        raw_path = (
            raw_value.decode("latin-1", errors="ignore")
            if isinstance(raw_value, bytes)
            else str(raw_value or "")
        )
        path_inputs = [path, scope.get("path", ""), raw_path]
        decoded_inputs = []
        for value in path_inputs:
            variants = _decode_path_variants(value)
            if variants is None:
                raise StarletteHTTPException(status_code=404)
            decoded_inputs.extend(variants)
        for value in decoded_inputs:
            if "\\" in value or "\x00" in value:
                raise StarletteHTTPException(status_code=404)
            segments = value.split("/")
            if ".." in segments or any(":" in segment for segment in segments):
                raise StarletteHTTPException(status_code=404)

        normalized = path.replace("\\", "/").lstrip("/")
        candidate_path = Path(*normalized.split("/")) if normalized else Path()
        roots = [Path(directory).resolve(strict=False) for directory in self.all_directories]
        if not roots:
            raise StarletteHTTPException(status_code=404)
        contained = False
        for root in roots:
            try:
                canonical_candidate = (root / candidate_path).resolve(strict=False)
            except (OSError, RuntimeError, ValueError):
                continue
            if not canonical_candidate.is_relative_to(root):
                continue
            contained = True
            canonical_relpath = canonical_candidate.relative_to(root).as_posix().casefold()
            if canonical_relpath == "uploads/listing" or canonical_relpath.startswith("uploads/listing/"):
                raise StarletteHTTPException(status_code=404)
        if not contained:
            raise StarletteHTTPException(status_code=404)
        return await super().get_response(normalized, scope)
