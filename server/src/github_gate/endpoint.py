"""Isolated Flask blueprint for authenticated GitHub webhook ingestion."""

import hashlib
import logging

from flask import Blueprint, jsonify, request

from .config import GateConfig
from .inbox import SQLiteWebhookStore
from .webhook import (
    WebhookAuthenticationError,
    WebhookPayloadError,
    parse_verified_webhook,
    validate_event_scope,
)

logger = logging.getLogger(__name__)


def create_webhook_blueprint(
    config: GateConfig,
    store: SQLiteWebhookStore,
    *,
    url_prefix: str = "/integrations/github",
    max_payload_bytes: int = 1_048_576,
) -> Blueprint:
    """Create an opt-in blueprint; caller explicitly registers it on a Flask app."""
    if max_payload_bytes < 1:
        raise ValueError("max_payload_bytes must be positive")
    blueprint = Blueprint("feyes_github_gate_webhooks", __name__, url_prefix=url_prefix)

    @blueprint.post("/webhook")
    def receive_webhook():
        if (
            request.content_length is not None
            and request.content_length > max_payload_bytes
        ):
            return jsonify({"accepted": False, "error": "payload_too_large"}), 413
        raw_body = request.get_data(cache=False, as_text=False)
        if len(raw_body) > max_payload_bytes:
            return jsonify({"accepted": False, "error": "payload_too_large"}), 413
        try:
            event = parse_verified_webhook(
                raw_body, request.headers, config.webhook_secret
            )
        except WebhookAuthenticationError:
            return jsonify({"accepted": False, "error": "unauthorized"}), 401
        except WebhookPayloadError as exc:
            return jsonify({"accepted": False, "error": str(exc)}), 400

        scope = validate_event_scope(event.event_name, event.payload, config)
        if not scope.accepted:
            logger.info(
                "Ignoring GitHub webhook outside configured scope: %s", scope.reason
            )
            return jsonify({"accepted": False, "ignored": True}), 202

        digest = hashlib.sha256(raw_body).hexdigest()
        try:
            result = store.enqueue(
                event.delivery_id, event.event_name, event.payload, digest
            )
        except Exception:
            logger.exception("Unable to persist GitHub webhook delivery")
            return (
                jsonify({"accepted": False, "error": "durable_acceptance_unavailable"}),
                503,
            )
        if result.payload_conflict:
            logger.error(
                "GitHub delivery ID was replayed with a different payload digest"
            )
            return (
                jsonify({"accepted": False, "error": "delivery_id_payload_conflict"}),
                409,
            )
        return (
            jsonify(
                {
                    "accepted": True,
                    "duplicate": not result.inserted,
                    "delivery_id": result.delivery_id,
                }
            ),
            202,
        )

    return blueprint
