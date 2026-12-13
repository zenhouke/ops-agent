from __future__ import annotations

from types import SimpleNamespace

from sqlmodel import Session

from app.core.connectors.network import NetworkConnector
from app.services.connector_factory import connector_factory
from app.services.asset_service import get_asset_record
from app.services.ssh_host_key_service import host_key_challenge


class AssetConnectionService:
    def test(self, session: Session, *, asset_id: int | None, asset_data) -> dict[str, object]:
        saved_asset = get_asset_record(session, asset_id) if asset_id is not None else None
        if asset_id is not None and saved_asset is None:
            raise ValueError("Asset not found")

        payload = asset_data.model_dump(exclude={"credential_secret"})
        payload["id"] = asset_id
        payload["asset_type"] = asset_data.asset_type.value
        payload["tags"] = list(asset_data.tags)
        # Reuse a stored proxy secret only for the same proxy endpoint and identity.
        proxy_fields = ("proxy_type", "proxy_host", "proxy_port", "proxy_username")
        if saved_asset is not None and asset_data.proxy_password is None and all(
            payload[field] == getattr(saved_asset, field) for field in proxy_fields
        ):
            payload["proxy_password_encrypted"] = saved_asset.proxy_password_encrypted
        transient_asset = SimpleNamespace(**payload)
        credential_override = (
            asset_data.credential_secret.get_secret_value()
            if asset_data.credential_secret is not None
            else None
        )
        connector = None
        try:
            connector = connector_factory(
                transient_asset,
                credential_secret_override=credential_override,
            )
            if isinstance(connector, NetworkConnector):
                facts = connector.connection_facts()
                return {
                    "success": True,
                    "message": "Network device connection succeeded.",
                    "detected_device_type": facts["deviceType"],
                    "detected_asset_type": facts["assetType"],
                    "prompt": facts["prompt"],
                }
            connector.open_interactive()
            return {
                "success": True,
                "message": "Connection succeeded.",
            }
        except Exception as exc:
            challenge = host_key_challenge(exc, asset_id)
            if challenge is None:
                raise
            return {"success": False, "message": str(exc), "host_key": challenge}
        finally:
            if connector is not None:
                connector.close()
