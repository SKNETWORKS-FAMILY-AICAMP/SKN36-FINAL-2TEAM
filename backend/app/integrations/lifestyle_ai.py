import json

import httpx


class LifestyleAIUnavailable(Exception):
    pass


class LifestyleAIClient:
    def __init__(self, client: httpx.Client, api_key: str, model: str) -> None:
        self.client = client
        self.api_key = api_key
        self.model = model

    def analyze(self, answers: list[dict[str, str]], facility_codes: tuple[str, ...]) -> dict:
        if not self.api_key:
            raise LifestyleAIUnavailable
        instructions = (
            "Propose Seoul housing recommendation preferences from categorical answers only. "
            "Return a JSON object with lifestyle_type and rationale as short Korean strings, and weights with "
            "housing_cost_weight, commute_weight, facility_weight, and facility_weights. "
            "Use 0 to 1 values, sum the top weights to 1, and sum the facility weights to 1 when active. "
            "Use only the listed facility codes. If a preference is unknown, explain the assumption; "
            "the initial suggested top weights are 0.45, 0.35, and 0.20. Keep the result a proposal."
        )
        try:
            result = self.client.post(
                "https://api.openai.com/v1/chat/completions", headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model, "store": False, "max_completion_tokens": 1000,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": instructions},
                        {"role": "user", "content": json.dumps(
                            {"answers": answers, "facility_codes": facility_codes}, ensure_ascii=False)},
                    ],
                }, timeout=15.0,
            )
            result.raise_for_status()
            choice = result.json()["choices"][0]
            if choice["finish_reason"] != "stop":
                raise LifestyleAIUnavailable
            payload = json.loads(choice["message"]["content"])
            if not isinstance(payload, dict):
                raise LifestyleAIUnavailable
            return payload
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise LifestyleAIUnavailable from None
