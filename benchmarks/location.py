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
        self.owner = self.location._synced[0][0]
        self.first = self.location.search.replace('v0=0', 'v0=1')
        self.second = self.location.search.replace('v0=0', 'v0=2')
        assert self.first != self.second

    def time_edit_one(self, owners):
        for _ in range(50):
            self.location.search = self.first
            self.location.search = self.second

    def teardown(self, owners):
        assert self.owner.value == 2


class Destroy(SingleRun):
    params = Query.params
    param_names = Query.param_names

    def setup(self, owners):
        self.locations = [synced_location(owners) for _ in range(20)]
        self.destroy = [location_destroy(location) for location in self.locations]
        self.session = mock_document().session_context

    def time_destroy(self, owners):
        for destroy in self.destroy:
            destroy(self.session)

    def teardown(self, owners):
        if hasattr(self, 'session'):
            # Older releases kept registrations with empty parameter mappings.
            assert not any(params for loc in self.locations for _, params, *_ in loc._synced)
