"""Optional client for **AI Studio** — local model management and inference.

AI Studio is a separate app that owns models and runs inference. This module is
a thin contract on top of it: it can *list* models, *ask* which model is loaded,
and *request* one inference. It does not load models, manage them, or
reimplement inference — those are AI Studio's job, and duplicating them here
would break the "no duplication" rule.

The envelope (the wire format) is shared and versioned (``vantage_contract``).
The three operations are::

    POST /vantage/v1/inference  → {"text": "...", "model": "...", ...}

Discovery is a separate read-only ``GET /vantage/v1/discover`` (see
:class:`jarvis.interop._base.ServiceClient`).

These paths are the *declared contract shape*, not verified live endpoints: no
real AI Studio was contacted. See the package docstring.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

from ._base import (
    EnvelopeError,
    ServiceClient,
    Status,
)

class AiStudioClient(ServiceClient):
    """Talks to AI Studio. Construct with ``base_url`` and a scoped credential."""

    service_name = "ai_studio"
    capabilities = ("list_models", "loaded", "inference", "generate_image")

    #: The URL paths for each capability. Discovery is shared; the rest are
    #: AI Studio's.
    _PATHS = {
        "discover": "/vantage/v1/discover",
        "list_models": "/vantage/v1/models",
        "loaded": "/vantage/v1/models/loaded",
        "inference": "/vantage/v1/inference",
        "generate_image": "/vantage/v1/images/generations",
    }

    def _endpoint(self, capability: str) -> str:
        try:
            return self._PATHS[capability]
        except KeyError:
            raise KeyError(f"AI Studio has no capability called {capability!r}")

    # -- typed result dataclasses -----------------------------------------

    @dataclass(frozen=True)
    class ModelsResult:
        status: Status
        models: Tuple["AiStudioClient.ModelInfo", ...] = ()
        detail: str = ""

        @property
        def ok(self) -> bool:
            return self.status is Status.SUCCEEDED

    @dataclass(frozen=True)
    class ModelInfo:
        id: str
        display_name: str = ""
        parameters: str = ""
        quantization: str = ""

        @classmethod
        def from_payload(cls, item: Mapping[str, Any]) -> "AiStudioClient.ModelInfo":
            if not isinstance(item, Mapping):
                raise EnvelopeError("a model entry must be a JSON object")
            model_id = item.get("id")
            if not isinstance(model_id, str) or not model_id:
                raise EnvelopeError("a model entry is missing a string 'id'")
            def _str(key: str) -> str:
                value = item.get(key, "")
                return value if isinstance(value, str) else ""
            return cls(id=model_id, display_name=_str("display_name"),
                       parameters=_str("parameters"), quantization=_str("quantization"))

    @dataclass(frozen=True)
    class LoadedResult:
        status: Status
        model_id: Optional[str] = None
        loaded: bool = False
        detail: str = ""

        @property
        def ok(self) -> bool:
            return self.status is Status.SUCCEEDED

    @dataclass(frozen=True)
    class InferenceResult:
        status: Status
        text: str = ""
        model_id: str = ""
        #: True when the outcome is ambiguous — inference may or may not have
        #: consumed compute. A caller must not treat this as a clean failure.
        outcome_unknown: bool = False
        detail: str = ""

        @property
        def ok(self) -> bool:
            return self.status is Status.SUCCEEDED

    # -- operations --------------------------------------------------------

    def list_models(self) -> "AiStudioClient.ModelsResult":
        """List the models AI Studio knows about."""
        status, envelope, detail = self.call("list_models", {}, consequential=False)
        if status is not Status.SUCCEEDED:
            return self.ModelsResult(status=status, detail=detail)
        raw_models = envelope.result.get("models")
        if not isinstance(raw_models, list):
            return self.ModelsResult(
                status=Status.REJECTED,
                detail="AI Studio's model list was not a list; it was refused.")
        try:
            models = tuple(self.ModelInfo.from_payload(m) for m in raw_models)
        except EnvelopeError as exc:
            return self.ModelsResult(
                status=Status.REJECTED,
                detail=f"AI Studio returned a malformed model entry ({exc}); "
                       "it was refused.")
        return self.ModelsResult(status=Status.SUCCEEDED, models=models, detail=detail)

    def loaded(self) -> "AiStudioClient.LoadedResult":
        """Which model, if any, AI Studio currently has loaded."""
        status, envelope, detail = self.call("loaded", {}, consequential=False)
        if status is not Status.SUCCEEDED:
            return self.LoadedResult(status=status, detail=detail)
        loaded = envelope.result.get("loaded")
        model_id = envelope.result.get("model_id")
        if not isinstance(loaded, bool):
            return self.LoadedResult(
                status=Status.REJECTED,
                detail="AI Studio's loaded-status was not a boolean; it was refused.")
        if model_id is not None and not isinstance(model_id, str):
            return self.LoadedResult(
                status=Status.REJECTED,
                detail="AI Studio's loaded model id was not a string; it was refused.")
        return self.LoadedResult(status=Status.SUCCEEDED, loaded=loaded,
                                 model_id=model_id, detail=detail)

    @dataclass(frozen=True)
    class ImageResult:
        status: Status
        image_bytes: bytes = b""
        model_id: str = ""
        outcome_unknown: bool = False
        detail: str = ""

        @property
        def ok(self) -> bool:
            return self.status is Status.SUCCEEDED and bool(self.image_bytes)

    def generate_image(self, prompt: str, *, size: str = "1024x1024",
                       model: str = "") -> "AiStudioClient.ImageResult":
        """Request one image generation from AI Studio (consequential).

        Note (B9): ``/vantage/v1/images/generations`` is authored against the
        declared ``vantage_contract`` envelope and is NOT yet live-verified
        against a running AI Studio server on this host.
        """
        import base64

        if not isinstance(prompt, str) or not prompt.strip():
            return self.ImageResult(status=Status.REJECTED,
                                    detail="image generation needs a non-empty prompt.")
        payload: Dict[str, Any] = {"prompt": prompt.strip(), "size": size or "1024x1024"}
        if model:
            payload["model"] = model
        status, envelope, detail = self.call("generate_image", payload, consequential=True)
        if status is not Status.SUCCEEDED:
            unknown = status in (Status.TIMEOUT, Status.DROPPED)
            return self.ImageResult(status=status, outcome_unknown=unknown, detail=detail)
        b64_data = envelope.result.get("b64_json")
        if not isinstance(b64_data, str) or not b64_data.strip():
            data_list = envelope.result.get("data")
            if isinstance(data_list, list) and data_list and isinstance(data_list[0], Mapping):
                b64_data = data_list[0].get("b64_json")
        if not isinstance(b64_data, str) or not b64_data.strip():
            return self.ImageResult(
                status=Status.REJECTED,
                detail="AI Studio's image response had no base64 'b64_json' payload; it was refused.",
            )
        try:
            raw = base64.b64decode(b64_data, validate=True)
        except Exception:
            return self.ImageResult(
                status=Status.REJECTED,
                detail="AI Studio returned malformed base64 image data; it was refused.",
            )
        model_id = envelope.result.get("model", "")
        return self.ImageResult(
            status=Status.SUCCEEDED,
            image_bytes=raw,
            model_id=model_id if isinstance(model_id, str) else "",
            detail=detail,
        )

    def infer(self, prompt: str, *, model: str = "",
              max_tokens: Optional[int] = None) -> "AiStudioClient.InferenceResult":
        """Request one inference.

        This is treated as **consequential** (it spends compute and is not
        idempotent): if the request is sent and the outcome is ambiguous, the
        result says ``outcome_unknown`` and the request is *not* retried.
        """
        if not isinstance(prompt, str) or not prompt.strip():
            return self.InferenceResult(status=Status.REJECTED,
                                        detail="an inference needs a non-empty prompt.")
        payload: Dict[str, Any] = {"prompt": prompt}
        if model:
            payload["model"] = model
        if max_tokens is not None:
            if not isinstance(max_tokens, int) or max_tokens <= 0:
                return self.InferenceResult(
                    status=Status.REJECTED,
                    detail="max_tokens must be a positive integer.")
            payload["max_tokens"] = max_tokens

        status, envelope, detail = self.call("inference", payload, consequential=True)
        if status is not Status.SUCCEEDED:
            unknown = status in (Status.TIMEOUT, Status.DROPPED)
            return self.InferenceResult(status=status, outcome_unknown=unknown,
                                        detail=detail)
        text = envelope.result.get("text")
        if not isinstance(text, str):
            # A 2xx whose body lacks a usable answer is a rejection, never an
            # empty success.
            return self.InferenceResult(
                status=Status.REJECTED,
                detail="AI Studio's inference response had no string 'text'; "
                       "it was refused.")
        model_id = envelope.result.get("model", "")
        return self.InferenceResult(status=Status.SUCCEEDED, text=text,
                                    model_id=model_id if isinstance(model_id, str) else "",
                                    detail=detail)
