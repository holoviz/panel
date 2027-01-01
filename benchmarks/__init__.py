import os

# Development builds otherwise inline bundles that releases load from the CDN.
os.environ['PANEL_INLINE'] = 'false'
