import concurrent.futures

from conftest import DEVELOPER, OWNER
from test_app_sessions import store_payments
from test_workspace import BASE, SCOPE, create_checkout, expect_api

DIRECTORY = "/workspace/accounts"
STAGING = BASE + "/environments/staging"


def new_developer(demo, name):
    invite = expect_api(demo, 201, SCOPE + "/invites", method="POST", body={"display_name": name})
    return expect_api(demo, 201, "/workspace/invite-acceptance", OWNER, "POST", {"token": invite["token"]})


def test_local_directory_and_offboarding_across_environments(demo):
    with demo.broker():
        create_checkout(demo)
        store_payments(demo)
        expect_api(demo, 204, STAGING, method="PUT")
        account = new_developer(demo, "Shared developer")
        actor = account["actor"]
        token = account["token"]
        path = DIRECTORY + "/" + actor
        member = STAGING + "/members/" + actor
        expect_api(demo, 403, DIRECTORY, token)
        expect_api(demo, 403, path, DEVELOPER, "DELETE")
        expect_api(demo, 404, STAGING + "/applications", token)
        grants = expect_api(demo, 200, DIRECTORY)
        assert grants == [{
            "id": actor, "display_name": "Shared developer", "created_at": grants[0]["created_at"],
            "disabled_at": None,
        }]
        assert token not in str(grants)
        expect_api(demo, 204, member, method="PUT", body={})
        assert {row["slug"] for row in expect_api(demo, 200, BASE + "/environments", token)} == {"dev", "staging"}
        issued = expect_api(demo, 201, SCOPE + "/app-sessions", token, "POST")
        expect_api(demo, 204, path, method="DELETE")
        expect_api(demo, 401, "/workspace/identity", token)
        expect_api(demo, 401, SCOPE + "/payments/status", issued["token"])
        expect_api(demo, 404, member, method="PUT", body={})
        expect_api(demo, 404, path, method="DELETE")
        for scope in (SCOPE, STAGING):
            assert actor not in {person["actor"] for person in expect_api(demo, 200, scope + "/members")}
            audit = expect_api(demo, 200, scope + "/activity?action=account%20disabled")
            assert [event["subject"] for event in audit] == [actor]
        assert expect_api(demo, 200, DIRECTORY)[0]["disabled_at"] is not None


def test_concurrent_offboarding_never_leaves_new_project_membership(demo):
    with demo.broker():
        create_checkout(demo)
        expect_api(demo, 204, STAGING, method="PUT")
        account = new_developer(demo, "Departing developer")
        actor = account["actor"]
        member = STAGING + "/members/" + actor
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            grant = pool.submit(demo.api, member, OWNER, "PUT", {"can_reveal": True})
            disable = pool.submit(demo.api, DIRECTORY + "/" + actor, OWNER, "DELETE")
            assert disable.result()[0] == 204
            assert grant.result()[0] in {204, 404}
        assert expect_api(demo, 200, STAGING + "/members") == []
        expect_api(demo, 401, BASE + "/environments", account["token"])


def test_directory_has_stable_cursor(demo):
    with demo.broker():
        create_checkout(demo)
        for index in range(3):
            new_developer(demo, f"Developer {index}")
        ordered = expect_api(demo, 200, DIRECTORY)
        first, = expect_api(demo, 200, DIRECTORY + "?limit=1")
        rest = expect_api(demo, 200, DIRECTORY + "?after=" + first["id"])
        assert [first, *rest] == ordered
        assert len(ordered) == 3
        expect_api(demo, 422, DIRECTORY + "?after=not-an-actor")
