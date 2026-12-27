from ..config import config
from ..pane.perspective import (
    PERSPECTIVE_VERSION, THEMES, Perspective, PerspectiveClickEvent,
)

PERSPECTIVE_THEMES = [theme for theme in THEMES if not theme.startswith('material')]

PERSPECTIVE_CDN = f"{config.npm_cdn}/@perspective-dev"
THEME_PATH = f"@perspective-dev/viewer@{PERSPECTIVE_VERSION}/dist/css/"
THEME_URL = f"{config.npm_cdn}/{THEME_PATH}"
CSS_URLS = [f"{THEME_URL}themes.css"]

__all__ = [
    'CSS_URLS', 'PERSPECTIVE_CDN', 'PERSPECTIVE_THEMES', 'PERSPECTIVE_VERSION',
    'THEME_PATH', 'THEME_URL', 'Perspective', 'PerspectiveClickEvent',
]
