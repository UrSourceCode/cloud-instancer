"""Platform-facing interfaces for the lifecycle service."""

import re


def service_token(config, credentials, platform):
    token = credentials[config.auth_refs[platform]]
    if (not isinstance(token, str) or not re.fullmatch("[A-Za-z0-9_-]{32,256}", token)
            or any(credentials.get(ref) == token for other, ref in config.auth_refs.items()
                   if other != platform)):
        raise ValueError("supply a dedicated service token for each platform")
    return token
