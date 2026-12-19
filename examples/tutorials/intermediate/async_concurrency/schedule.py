from turbine_data import refresh_turbines

import panel as pn

pn.state.schedule_task("refresh_turbines", refresh_turbines, period="1h")
