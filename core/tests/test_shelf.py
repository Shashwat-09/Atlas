from buddy import db, shelf


def test_shelf_add_list_remove(tmp_path):
    db.connect()
    a = tmp_path / "report.pdf"
    a.write_bytes(b"x" * 2048)
    b = tmp_path / "photo.png"
    b.write_bytes(b"y" * 10)
    assert shelf.add([str(a), str(b), str(tmp_path / "missing.txt"), str(tmp_path)]) == 2  # files only
    names = [i["name"] for i in shelf.items()]
    assert set(names) >= {"report.pdf", "photo.png"}
    item = next(i for i in shelf.items() if i["name"] == "report.pdf")
    assert item["size"] == 2048 and shelf.get(item["id"]) == a.resolve()
    shelf.add([str(a)])  # adding again moves it to the top, no duplicate
    assert [i["name"] for i in shelf.items()].count("report.pdf") == 1
    b.unlink()  # a file deleted elsewhere drops off the shelf
    assert "photo.png" not in [i["name"] for i in shelf.items()]
    shelf.remove(item["id"])
    assert a.exists()  # taking it off the shelf never deletes the file
    assert "report.pdf" not in [i["name"] for i in shelf.items()]
