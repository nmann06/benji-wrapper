import base64
import os

from jarvis_code import attach

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


def test_image_block_is_base64_with_its_type():
    block = attach.image_block(PNG)
    assert block["source"]["media_type"] == "image/png"
    assert base64.b64decode(block["source"]["data"]) == PNG
    assert attach.image_block(b"\xff\xd8\xff\xe0rest")["source"]["media_type"] == "image/jpeg"
    assert attach.image_block(b"not an image") is None
    assert attach.image_block(PNG + b"\0" * attach.MAX_IMAGE_BYTES) is None  # too big for a block


def test_pasted_paths_only_when_the_paste_is_nothing_but_files(tmp_path):
    shot = tmp_path / "my shot.png"
    shot.write_bytes(PNG)
    notes = tmp_path / "notes.txt"
    notes.write_text("alpha")
    assert attach.pasted_paths(f"'{shot}' ") == [str(shot)]  # VTE's drag and drop
    assert attach.pasted_paths(str(shot).replace(" ", "\\ ")) == [str(shot)]  # macOS terminals
    assert attach.pasted_paths(str(shot)) == [str(shot)]  # unquoted, spaces and all
    assert attach.pasted_paths(f"file://{str(shot).replace(' ', '%20')}") == [str(shot)]
    assert attach.pasted_paths(f"'{shot}' {notes}") == [str(shot), str(notes)]
    assert attach.pasted_paths(f"look at {notes}") is None
    assert attach.pasted_paths(f"{notes} {tmp_path / 'missing.txt'}") is None
    assert attach.pasted_paths("notes.txt") is None  # a bare name could be any word
    assert attach.pasted_paths(str(tmp_path)) is None  # a folder


def test_mention_is_relative_inside_the_folder_and_quoted_with_spaces(tmp_path):
    assert attach.mention(str(tmp_path / "a.txt"), str(tmp_path)) == "@a.txt"
    assert attach.mention(str(tmp_path / "a b.txt"), str(tmp_path)) == '@"a b.txt"'
    assert attach.mention("/etc/hosts", str(tmp_path)) == "@/etc/hosts"


def test_with_images_puts_the_images_a_prompt_refers_to_first():
    images = {1: {"type": "image", "n": 1}, 2: {"type": "image", "n": 2}}
    assert attach.with_images("no pictures", images) == "no pictures"
    content = attach.with_images("[Image #2] and [Image #2] vs [Image #9]", images)
    assert content == [images[2], {"type": "text", "text": "[Image #2] and [Image #2] vs [Image #9]"}]


def test_uri_list(tmp_path):
    (tmp_path / "a b.pdf").write_bytes(b"%PDF")
    uris = f"# comment\r\nfile://{tmp_path}/a%20b.pdf\r\nfile:///nowhere/x\r\n"
    assert attach.uri_list(uris) == [os.path.join(str(tmp_path), "a b.pdf")]
