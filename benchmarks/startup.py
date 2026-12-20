class Startup:
    number = 1
    repeat = 3
    warmup_time = 0

    def timeraw_import(self):
        return 'import panel'

    def timeraw_extension(self):
        return 'import panel as pn; pn.extension()'

    def timeraw_extensions(self):
        return "import panel as pn; pn.extension('tabulator', 'plotly')"
