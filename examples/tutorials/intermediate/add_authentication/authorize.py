import panel as pn

ALLOWED_USERS = {"alice", "bob"}


def authorize(user_info):
    return pn.state.user in ALLOWED_USERS


pn.config.authorize_callback = authorize
