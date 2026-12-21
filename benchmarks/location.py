import param

from panel.io.location import Location

from ._util import SingleRun, location_destroy, mock_document


def synced_location(owners):
    location = Location()
    for i in range(owners):
        location.sync(Owner(), {'value': f'v{i}'})
    return location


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
        self.location = synced_location(owners)
        self.original = self.location.search
        self.search = self.original.replace('v0=0', 'v0=1')
        assert self.search != self.original

    def time_edit_one(self, owners):
        for _ in range(50):
            self.location.search = self.search
            self.location.search = self.original


class Destroy(SingleRun):
    params = Query.params
    param_names = Query.param_names

    def setup(self, owners):
        self.destroy = [location_destroy(synced_location(owners)) for _ in range(20)]
        self.session = mock_document().session_context

    def time_destroy(self, owners):
        for destroy in self.destroy:
            destroy(self.session)
