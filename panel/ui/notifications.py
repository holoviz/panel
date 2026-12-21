"""
The Material UI notification area.
"""
from panel_material_ui.notifications import NotificationArea
from panel_material_ui.theme import MaterialDesign

# panel-material-ui releases that predate the per-design notification area
# replace the area type globally instead, which panel.ui undoes on import.
MaterialDesign._notification_area = NotificationArea

__all__ = (
    "NotificationArea",
)
