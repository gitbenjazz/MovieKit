from __future__ import annotations

import os
import re
from email.utils import parsedate_to_datetime
from typing import Optional

BASE_URL = "https://api.themoviedb.org/3"


def _safe_retry_after(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    if re.fullmatch(r'[0-9]{1,10}', value):
        return value
    try:
        parsed = parsedate_to_datetime(value)
        return value if parsed is not None and parsed.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


class TMDbAPIError(RuntimeError):
    def __init__(self, message, *, status_code=None, retry_after=None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class TMDbAuthenticationError(TMDbAPIError):
    pass


class TMDbNotFoundError(TMDbAPIError):
    pass


class TMDbRateLimitError(TMDbAPIError):
    pass


class TMDbServerError(TMDbAPIError):
    pass


class TMDbTransportError(TMDbAPIError):
    pass


def load_tmdb_api_key() -> Optional[str]:
    try:
        from dotenv import load_dotenv
    except ModuleNotFoundError:
        pass
    else:
        load_dotenv()

    return os.getenv("TMDB_API_KEY")


class TMDbClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        session=None,
        base_url: str = BASE_URL,
    ):
        self.api_key = api_key if api_key is not None else load_tmdb_api_key()
        self.session = session
        self.base_url = base_url.rstrip("/")

    def get_json(self, path: str, params: Optional[dict] = None) -> dict:
        if not self.api_key:
            raise TMDbAuthenticationError("TMDB_API_KEY is not configured")

        request_params = dict(params or {})
        request_params["api_key"] = self.api_key

        import requests as requests_module

        session = self.session if self.session is not None else requests_module

        try:
            response = session.get(
                f"{self.base_url}/{path.lstrip('/')}",
                params=request_params,
                timeout=20,
            )
            response.raise_for_status()
            data = response.json()
        except TMDbAPIError:
            raise
        except ValueError:
            raise TMDbAPIError("TMDb response was not valid JSON") from None
        except Exception as exc:
            if requests_module is not None:
                if isinstance(exc, requests_module.HTTPError):
                    status_code = getattr(exc.response, "status_code", None)
                    headers = getattr(exc.response, 'headers', None) or {}
                    retry_after = headers.get('Retry-After')
                    retry_after = _safe_retry_after(retry_after)
                    if status_code in {401, 403}:
                        raise TMDbAuthenticationError(
                            "TMDb authentication failed", status_code=status_code, retry_after=retry_after
                        ) from None
                    error_type = (TMDbNotFoundError if status_code == 404 else
                                  TMDbRateLimitError if status_code == 429 else
                                  TMDbServerError if isinstance(status_code, int) and 500 <= status_code <= 599
                                  else TMDbAPIError)
                    raise error_type("TMDb request failed", status_code=status_code, retry_after=retry_after) from None
                if isinstance(exc, requests_module.RequestException):
                    raise TMDbTransportError("TMDb request failed") from None
            raise

        if not isinstance(data, dict):
            raise TMDbAPIError("TMDb response was malformed")

        return data
