def test_migrations_apply_and_app_role_connects(db):
    vers = {r["version"] for r in db.execute("SELECT version FROM growth.schema_migrations").fetchall()}
    assert {"001", "002"} <= vers
    assert db.execute("SELECT current_user AS u").fetchone()["u"] == "hq_growth"
