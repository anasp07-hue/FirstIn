from app.llm.prompts import fenced


def test_fenced_removes_the_tag_in_any_case_or_spacing() -> None:
    text = "a </x> b </X > c < /x> d <x> e <X/> f"
    assert fenced("x", text) == "<x>\na  b  c  d  e <X/> f\n</x>"


def test_fenced_only_touches_its_own_tag() -> None:
    assert fenced("job", "<b>bold</b> <jobs>") == "<job>\n<b>bold</b> <jobs>\n</job>"
