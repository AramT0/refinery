"""Requests to SonarQube's web API."""

import logging
from urllib.parse import urlsplit
import requests
from core.config import SetupError

logger = logging.getLogger(__name__)

class PermissionDenied(SetupError):
    """The token is valid, but may not read what was asked for (HTTP 403)."""

def sonar_get(url, headers, api_timeout, params=None):
    """GET request to SonarQube with errors a user can act on."""

    server = "{0.scheme}://{0.netloc}".format(urlsplit(url))

    try:
        response = requests.get(url, params=params, headers=headers, timeout=api_timeout)
    except requests.exceptions.ConnectionError as error:
        raise SetupError(
            f"SonarQube is not reachable at {server}. Start it (for example "
            "'docker compose up -d') or set SONAR_HOST_URL to its address."
        ) from error
    except requests.exceptions.Timeout as error:
        raise SetupError(
            f"SonarQube at {server} did not answer within {api_timeout} seconds."
        ) from error

    logger.debug("API response status code: %s", response.status_code)

    if response.status_code == 403:
        raise PermissionDenied(
            f"SonarQube at {server} accepts the token, but does not allow it to use "
            f"{urlsplit(url).path} (HTTP 403). Check SONAR_TOKEN: it must be a User Token "
            "of a user who may browse and analyze the project."
        )

    if response.status_code == 401:
        raise SetupError(
            f"SonarQube at {server} rejected the token (HTTP {response.status_code}). "
            "Check SONAR_TOKEN: it must be a valid User Token."
        )

    if not response.ok:
        raise SetupError(
            f"SonarQube at {server} returned HTTP {response.status_code} for {urlsplit(url).path}."
        )

    return response
