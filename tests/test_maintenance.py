from claimsos.maintenance import purge_files, summary
from claimsos.store import Store


def test_purge_removes_only_that_channels_files(tmp_path):
    st = Store(tmp_path / "db.sqlite", tmp_path / "files")
    for channel, contact in (("telegram", "1"), ("email", "a@example.com")):
        c = st.create_claim(channel, contact, None, "vmi")
        path = st.save_file_bytes(c["ref"], "ab" * 32, "x.jpg", b"data")
        st.add_file(c["id"], filename="x.jpg", mime="image/jpeg", size=4, sha256="ab" * 32,
                    path=str(path), kind="image")
    before = summary(st)
    assert before["files_telegram"] == 1 and before["files_email"] == 1 and before["files_on_disk"] == 2
    rows, disk = purge_files(st, "telegram")
    after = summary(st)
    assert (rows, disk) == (1, 1)
    assert "files_telegram" not in after and after["files_email"] == 1 and after["files_on_disk"] == 1
    assert after["claims_telegram"] == 1
