class Startup:
    number = 1
    repeat = 6
    warmup_time = 0

    def timeraw_import(self):
        return 'import panel'

    def timeraw_extension(self):
        return 'pn.extension()', 'import panel as pn'

    def timeraw_extensions(self):
        return "pn.extension('tabulator', 'plotly')", 'import panel as pn'

    def timeraw_first_root(self):
        return 'pn.Column(pn.widgets.IntSlider()).get_root()', 'import panel as pn'

    def timeraw_first_template(self):
        return "pn.template.BootstrapTemplate(main=['hello']).server_doc()", 'import panel as pn'
