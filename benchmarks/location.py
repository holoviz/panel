import param

from bokeh.document import Document

from panel.io.document import MockSessionContext
from panel.io.location import Location

from ._util import SingleRun, destroy_location


class Owner(param.Parameterized):
    value = param.Integer()


class Query(SingleRun):
    params = [10, 20, 40]
    param_names = ['owners']

    def setup(self, owners):
        self.registrations = [(Owner(), {'value': f'v{i}'}) for i in range(owners)]
        self.location = Location()

    def time_register(self, owners):
        for owner, mapping in self.registrations:
            self.location.sync(owner, mapping)


class SyncedQuery(SingleRun):
    params = Query.params
    param_names = Query.param_names

    def setup(self, owners):
        self.location = Location()
        self.owners = [Owner() for _ in range(owners)]
        for i, owner in enumerate(self.owners):
            self.location.sync(owner, {'value': f'v{i}'})
        self.search = self.location.search.replace('v0=0', 'v0=1')
        self.session = MockSessionContext(Document())

    def time_edit_one(self, owners):
        self.location.search = self.search

    def time_destroy(self, owners):
        destroy_location(self.location, self.session)
