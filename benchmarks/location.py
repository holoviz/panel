import param

from panel.io.location import Location

from ._util import SingleRun, location_destroy, mock_document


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


class Synced(SingleRun):
    params = Query.params
    param_names = Query.param_names

    def setup(self, owners):
        self.location = Location()
        self.owners = [Owner() for _ in range(owners)]
        for i, owner in enumerate(self.owners):
            self.location.sync(owner, {'value': f'v{i}'})


class SyncedQuery(Synced):
    def setup(self, owners):
        super().setup(owners)
        self.original = self.location.search
        self.search = self.original.replace('v0=0', 'v0=1')
        assert self.search != self.original

    def time_edit_one(self, owners):
        for _ in range(50):
            self.location.search = self.search
            self.location.search = self.original


class Destroy(Synced):
    def setup(self, owners):
        super().setup(owners)
        self.destroy = location_destroy(self.location)
        self.session = mock_document().session_context

    def time_destroy(self, owners):
        self.destroy(self.session)
