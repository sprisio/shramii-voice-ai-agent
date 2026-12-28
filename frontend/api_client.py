"""Only this module communicates with the backend. No request retries."""

import httpx


class Problem(Exception):
    pass


class Client:
    def __init__(self, base, token, transport=None):
        self.token = token
        self.http = httpx.Client(
            base_url=base,
            timeout=httpx.Timeout(120, connect=3),
            transport=transport,
            trust_env=False,
        )

    def request(self, path, body=None, *, protected=False):
        if protected and not self.token:
            raise Problem("Operator access requires OPERATOR_TOKEN in the server environment.")
        headers = {"Authorization": "Bearer " + self.token} if protected else {}
        try:
            r = self.http.request(
                "GET" if body is None else "POST", path, json=body, headers=headers
            )
            if not r.is_success and not (path == "/ready" and r.status_code == 503):
                raise Problem(
                    {
                        400: "The reply or resolution was rejected. Check the current request.",
                        401: "Operator access denied. Check the server credential.",
                        403: "This action requires operator access.",
                        404: "No matching record in this cohort. Check the identifier.",
                        409: "Booking or workflow conflict. Refresh before taking "
                        "another action.",
                        422: "Invalid input. Check the identifier, fields and text length.",
                        503: "A required service is unavailable. Check API readiness.",
                    }.get(
                        r.status_code,
                        "Backend error. Inspect the current state before retrying.",
                    )
                )
            data = r.json()
            expected = (
                list
                if path.split("?")[0]
                in ("/visits", "/technicians", "/waiting-list", "/reviews")
                else dict
            )
            if not isinstance(data, expected) or (
                expected is list and not all(isinstance(v, dict) for v in data)
            ):
                raise ValueError
            return data
        except httpx.TimeoutException:
            raise Problem(
                "Request timed out. Check the saved run before submitting again."
            ) from None
        except httpx.HTTPError:
            raise Problem("API unreachable. Check the backend and local port.") from None
        except ValueError:
            raise Problem("Unexpected API response. Check the backend version.") from None

    def operator(self, path, body=None):
        return self.request(path, body, protected=True)
