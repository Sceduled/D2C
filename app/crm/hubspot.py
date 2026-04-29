"""
HubSpot CRM adapter.

Uses HubSpot Private App token (no OAuth needed).
Get token: HubSpot → Settings → Integrations → Private Apps.

Required scopes: crm.objects.contacts.write, crm.objects.deals.write,
                 crm.objects.notes.write, crm.objects.contacts.read

Brand config:
  "crm": {
    "provider": "hubspot",
    "api_key": "pat-na1-...",
    "pipeline_id": "default",
    "deal_stage_active":    "appointmentscheduled",
    "deal_stage_recovered": "closedwon",
    "deal_stage_handoff":   "decisionmakerboughtin"
  }
"""

import httpx
from app.crm.base import BaseCRM

_BASE = "https://api.hubapi.com/crm/v3/objects"


class HubSpotCRM(BaseCRM):
    def __init__(self, config: dict) -> None:
        self._token = config["api_key"]
        self._pipeline = config.get("pipeline_id", "default")
        self._stage_active    = config.get("deal_stage_active",    "appointmentscheduled")
        self._stage_recovered = config.get("deal_stage_recovered", "closedwon")
        self._stage_handoff   = config.get("deal_stage_handoff",   "decisionmakerboughtin")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}

    def _find_contact(self, phone: str) -> str | None:
        resp = httpx.post(
            f"{_BASE}/contacts/search",
            headers=self._headers(),
            json={"filterGroups": [{"filters": [
                {"propertyName": "phone", "operator": "EQ", "value": phone}
            ]}], "limit": 1},
            timeout=10,
        )
        results = resp.json().get("results", [])
        return results[0]["id"] if results else None

    def _upsert_contact(self, payload: dict) -> str | None:
        props = {
            "phone":     payload.get("phone", ""),
            "firstname": (payload.get("name") or "").split()[0] if payload.get("name") else "",
            "email":     payload.get("email") or "",
            "company":   payload.get("brand_name", ""),
        }
        contact_id = self._find_contact(payload.get("phone", ""))
        if contact_id:
            httpx.patch(
                f"{_BASE}/contacts/{contact_id}",
                headers=self._headers(),
                json={"properties": props},
                timeout=10,
            )
        else:
            resp = httpx.post(
                f"{_BASE}/contacts",
                headers=self._headers(),
                json={"properties": props},
                timeout=10,
            )
            contact_id = resp.json().get("id")
        return contact_id

    def _create_deal(self, contact_id: str | None, payload: dict, stage: str) -> str | None:
        props = {
            "dealname":    f"[D2C] {payload.get('name') or payload.get('phone')} — {payload.get('intent_event')}",
            "amount":      str(payload.get("cart_value") or 0),
            "dealstage":   stage,
            "pipeline":    self._pipeline,
            "description": f"Sequence {payload.get('sequence_id')} | Brand: {payload.get('brand_id')}",
        }
        resp = httpx.post(
            f"{_BASE}/deals",
            headers=self._headers(),
            json={"properties": props},
            timeout=10,
        )
        deal_id = resp.json().get("id")
        if deal_id and contact_id:
            httpx.put(
                f"{_BASE}/deals/{deal_id}/associations/contacts/{contact_id}/3",
                headers=self._headers(),
                timeout=10,
            )
        return deal_id

    def _add_note(self, contact_id: str | None, body: str) -> None:
        resp = httpx.post(
            f"{_BASE}/notes",
            headers=self._headers(),
            json={"properties": {"hs_note_body": body, "hs_timestamp": "0"}},
            timeout=10,
        )
        note_id = resp.json().get("id")
        if note_id and contact_id:
            httpx.put(
                f"{_BASE}/notes/{note_id}/associations/contacts/{contact_id}/202",
                headers=self._headers(),
                timeout=10,
            )

    def push_event(self, event_type: str, payload: dict) -> None:
        contact_id = self._upsert_contact(payload)

        if event_type == "sequence_started":
            self._create_deal(contact_id, payload, self._stage_active)

        elif event_type == "sequence_recovered":
            contact_id = contact_id or self._find_contact(payload.get("phone", ""))
            self._add_note(contact_id, f"Recovered — order placed. Sequence {payload.get('sequence_id')}")
            # Update deal stage if we can find it (best-effort)
            if contact_id:
                deals_resp = httpx.post(
                    f"{_BASE}/deals/search",
                    headers=self._headers(),
                    json={"filterGroups": [{"filters": [
                        {"propertyName": "description", "operator": "CONTAINS_TOKEN",
                         "value": f"Sequence {payload.get('sequence_id')}"}
                    ]}], "limit": 1},
                    timeout=10,
                )
                deals = deals_resp.json().get("results", [])
                if deals:
                    httpx.patch(
                        f"{_BASE}/deals/{deals[0]['id']}",
                        headers=self._headers(),
                        json={"properties": {"dealstage": self._stage_recovered}},
                        timeout=10,
                    )

        elif event_type == "sequence_handed_off":
            self._add_note(contact_id, f"Handed off to human. Trigger: {payload.get('trigger_message', '')}")

        elif event_type == "contact_opted_out":
            if contact_id:
                httpx.patch(
                    f"{_BASE}/contacts/{contact_id}",
                    headers=self._headers(),
                    json={"properties": {"hs_email_optout": "true"}},
                    timeout=10,
                )

        elif event_type == "conversation_reply":
            self._add_note(contact_id, f"AI conversation reply sent. Turns: {payload.get('turns', 0)}")
