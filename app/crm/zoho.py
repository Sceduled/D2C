"""
Zoho CRM adapter.

Uses Zoho CRM v3 REST API with a self-client OAuth access token.
To get a long-lived token: Zoho API Console → Self Client → generate token
with scopes: ZohoCRM.modules.leads.ALL, ZohoCRM.modules.contacts.ALL,
             ZohoCRM.modules.notes.ALL

Brand config:
  "crm": {
    "provider": "zoho",
    "api_key": "<access_token>",
    "data_center": "com"    (or "eu", "in", "com.au", "jp")
  }

Note: Zoho access tokens expire. For production, implement OAuth refresh flow
or use a Zoho server-to-server token (available on paid plans).
"""

import httpx
from app.crm.base import BaseCRM


class ZohoCRM(BaseCRM):
    def __init__(self, config: dict) -> None:
        self._token = config["api_key"]
        dc = config.get("data_center", "com")
        self._base = f"https://www.zohoapis.{dc}/crm/v3"

    def _headers(self) -> dict:
        return {"Authorization": f"Zoho-oauthtoken {self._token}",
                "Content-Type": "application/json"}

    def _upsert_lead(self, payload: dict) -> None:
        data = {
            "Last_Name": payload.get("name") or payload.get("phone") or "Unknown",
            "Phone":     payload.get("phone", ""),
            "Email":     payload.get("email") or "",
            "Lead_Source": "D2C Agent",
            "Company":   payload.get("brand_name", ""),
            "Description": f"Seq {payload.get('sequence_id')} | {payload.get('intent_event')}",
        }
        if payload.get("cart_value"):
            data["Annual_Revenue"] = float(payload["cart_value"])

        httpx.post(
            f"{self._base}/Leads/upsert",
            headers=self._headers(),
            json={"data": [data], "duplicate_check_fields": ["Phone"]},
            timeout=10,
        )

    def _add_note(self, phone: str, title: str, content: str) -> None:
        leads_resp = httpx.get(
            f"{self._base}/Leads/search",
            headers=self._headers(),
            params={"criteria": f"(Phone:equals:{phone})"},
            timeout=10,
        )
        results = leads_resp.json().get("data", [])
        if not results:
            return
        lead_id = results[0]["id"]
        httpx.post(
            f"{self._base}/Notes",
            headers=self._headers(),
            json={"data": [{
                "Note_Title":   title,
                "Note_Content": content,
                "Parent_Id":    lead_id,
                "$se_module":   "Leads",
            }]},
            timeout=10,
        )

    def push_event(self, event_type: str, payload: dict) -> None:
        phone = payload.get("phone", "")

        if event_type == "sequence_started":
            self._upsert_lead(payload)

        elif event_type == "sequence_recovered":
            self._add_note(phone, "Recovered", f"Order placed. Sequence {payload.get('sequence_id')}")
            # Mark lead as converted (best-effort field update)
            leads_resp = httpx.get(
                f"{self._base}/Leads/search",
                headers=self._headers(),
                params={"criteria": f"(Phone:equals:{phone})"},
                timeout=10,
            )
            results = leads_resp.json().get("data", [])
            if results:
                httpx.put(
                    f"{self._base}/Leads/{results[0]['id']}",
                    headers=self._headers(),
                    json={"data": [{"Lead_Status": "Converted"}]},
                    timeout=10,
                )

        elif event_type == "sequence_handed_off":
            self._add_note(phone, "Handed off",
                           f"Human handoff. Trigger: {payload.get('trigger_message', '')}")

        elif event_type == "contact_opted_out":
            leads_resp = httpx.get(
                f"{self._base}/Leads/search",
                headers=self._headers(),
                params={"criteria": f"(Phone:equals:{phone})"},
                timeout=10,
            )
            results = leads_resp.json().get("data", [])
            if results:
                httpx.put(
                    f"{self._base}/Leads/{results[0]['id']}",
                    headers=self._headers(),
                    json={"data": [{"Email_Opt_Out": True, "Lead_Status": "Not Contacted"}]},
                    timeout=10,
                )

        elif event_type == "conversation_reply":
            self._add_note(phone, "AI reply", f"Conversation turns: {payload.get('turns', 0)}")
