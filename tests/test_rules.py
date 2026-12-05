from conftest import codes, fixed, source
from straightface.engine import check


# SF2xx docstrings

def test_docstring_restating_name():
    assert codes('def get_user_by_id(user_id):\n    """Get the user by id."""\n    return db[user_id]\n') == ["SF201"]


def test_docstring_with_information_is_fine():
    assert codes('def hour(self):\n    """hour (0-23)"""\n    return self._hour\n') == []
    assert codes('def get_user(uid):\n    """Get the user, raising if they were deleted."""\n    return db[uid]\n') == []


def test_docstring_longer_than_code():
    code = '''
    def add(a, b):
        """Add two numbers.

        Args:
            a: The first number.
            b: The second number.

        Returns:
            The sum.
        """
        return a + b
    '''
    assert codes(code) == ["SF202"]


# SF3xx hedging

def test_swallowed_exception():
    code = '''
    def load(path):
        try:
            return open(path).read()
        except Exception as e:
            logger.warning(f"failed: {e}")
            return None
    '''
    assert codes(code) == ["SF301"]


def test_specific_or_reraising_except_is_fine():
    assert codes("try:\n    x()\nexcept KeyError:\n    pass\n") == []
    assert codes("try:\n    x()\nexcept Exception:\n    log.exception('boom')\n    raise\n") == []


def test_try_that_cannot_raise():
    assert "SF302" in codes("try:\n    value = 42\nexcept Exception:\n    value = None\n")


def test_guessing_key_spellings():
    assert codes('cid = r.get("customer_id") or r.get("customerId")\n') == ["SF303"]
    assert codes('cid = r.get("customer_id", r.get("customerId"))\n') == ["SF303"]


def test_different_keys_are_not_guessing():
    assert codes('d = env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")\n') == []


def test_production_code_checking_for_tests():
    code = "import sys\nif 'pytest' in sys.modules:\n    x = 1\n"
    assert codes(code) == ["SF304"]


def test_test_files_may_check_for_tests():
    src = source("import sys\nif 'pytest' in sys.modules:\n    x = 1\n", path="tests/test_x.py")
    assert check(src) == []


def test_alias_is_opt_in():
    code = "def fetch():\n    pass\n\nget = fetch\n"
    assert codes(code) == []
    assert codes(code, extend_select={"SF305"}) == ["SF305"]


# SF4xx naming

SF401 = {"extend_select": {"SF401"}}
SF501 = {"extend_select": {"SF501"}}


def test_generic_names_are_opt_in():
    assert codes("processed_list = []\n") == []


def test_padded_names_always_flagged():
    assert codes("processed_list = []\n", **SF401) == ["SF401"]
    assert codes("def f():\n    data2 = 1\n    return data2\n", **SF401) == ["SF401"]


def test_plain_generic_names_only_in_big_scopes():
    small = "def f(x):\n    result = x * 2\n    return result\n"
    assert codes(small, **SF401) == []
    big = "def f(x):\n    result = x\n" + "    x += 1\n" * 20 + "    return result\n"
    assert codes(big, **SF401) == ["SF401"]


def test_loop_variables_are_fine():
    assert codes("for item in items:\n    print(item)\n", **SF401) == []


def test_allowed_names_config():
    assert codes("processed_list = []\n", allowed_names={"processed_list"}, **SF401) == []


# SF5xx structure

def test_pass_through_wrapper_used_once():
    code = "def fetch(url):\n    return requests.get(url)\n\nfetch('x')\n"
    assert codes(code) == []
    assert codes(code, **SF501) == ["SF501"]


def test_wrapper_used_twice_is_reuse():
    code = "def fetch(url):\n    return requests.get(url)\n\nfetch('x')\nfetch('y')\n"
    assert codes(code, **SF501) == []


def test_one_liner_that_transforms_is_fine():
    assert codes("def area(r):\n    return 3.14159 * r * r\n\narea(2)\n", **SF501) == []


def test_single_use_constant_is_opt_in():
    code = "TIMEOUT = 30\n\ndef f():\n    return TIMEOUT\n"
    assert codes(code) == []
    assert codes(code, extend_select={"SF502"}) == ["SF502"]


# SF6xx boilerplate

def test_example_usage_block_removed():
    code = '''
    def add(a, b):
        return a + b


    # Example usage:
    result = add(2, 3)
    print(result)
    '''
    assert fixed(code) == "def add(a, b):\n    return a + b\n"


def test_example_block_kept_when_code_above_uses_it():
    code = '''
    def show():
        print(config)


    # Example usage
    config = {"debug": True}
    show()
    '''
    out = fixed(code)
    assert "config = " in out


def test_parameter_sharing_a_name_is_not_a_use():
    code = '''
    def total(orders):
        return sum(orders)


    # Example usage
    orders = [1, 2]
    print(total(orders))
    '''
    assert "orders = [1, 2]" not in fixed(code)


def test_demo_main_needs_strip_main():
    code = '''
    def add(a, b):
        return a + b


    if __name__ == "__main__":
        print(add(2, 3))
        print(add(5, 7))
    '''
    assert codes(code) == ["SF602"]
    assert "__main__" in fixed(code)
    assert fixed(code, strip_main=True) == "def add(a, b):\n    return a + b\n"


def test_real_entry_points_are_left_alone():
    assert codes('def main():\n    pass\n\nif __name__ == "__main__":\n    main()\n') == []
    cli = 'import sys\n\nif __name__ == "__main__":\n    print(sys.argv)\n    run(sys.argv[1])\n'
    assert codes(cli) == []


# SF7xx reuse

def test_duplicate_function_with_renamed_locals():
    code = '''
    def load_rows(path: str) -> list:
        """Read rows."""
        rows = []
        with open(path) as fh:
            for line in fh:
                rows.append(line.split(","))
        return rows


    def read_records(filename):
        records = []
        with open(filename) as f:
            for raw in f:
                records.append(raw.split(","))
        return records
    '''
    assert codes(code) == ["SF701", "SF701"]


def test_different_constants_are_not_duplicates():
    a = "def a(p):\n    r = []\n    for x in p:\n        r.append(x.split(','))\n    r.sort()\n    return r\n"
    b = a.replace("def a", "def b").replace("','", "';'")
    assert codes(a + "\n\n" + b) == []


def test_small_functions_are_not_duplicates():
    assert codes("def a(x):\n    return x + 1\n\n\ndef b(y):\n    return y + 1\n") == []


def test_kwargs_unpacking_fingerprints():
    code = "def a(**kw):\n    x = f(**kw)\n    y = g(x, **kw)\n    z = h(y)\n    w = k(z)\n    return w\n"
    assert codes(code + "\n\n" + code.replace("def a", "def b")) == ["SF701", "SF701"]


# SF306 import-fallback

def _project(tmp_path, deps, extra=""):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "app"\ndependencies = [' + ", ".join(f'"{d}"' for d in deps) + "]\n" + extra)
    return tmp_path


def test_import_fallback_on_required_package(tmp_path):
    root = _project(tmp_path, ["requests>=2", "PyYAML"])
    code = "try:\n    import requests\nexcept ImportError:\n    requests = None\n"
    assert codes(code, root=root) == ["SF306"]
    assert codes(code.replace("requests", "yaml"), root=root) == ["SF306"]  # PyYAML imports as yaml


def test_import_fallback_leaves_optional_and_conditional_deps(tmp_path):
    root = _project(tmp_path, ['tomli; python_version < "3.11"'],
                    '[project.optional-dependencies]\nfast = ["orjson"]\n')
    for module in ("tomli", "orjson", "numpy"):
        assert codes(f"try:\n    import {module}\nexcept ImportError:\n    {module} = None\n", root=root) == []


def test_import_fallback_leaves_from_imports_and_submodules(tmp_path):
    root = _project(tmp_path, ["urllib3"])
    # Names move between versions and contrib modules need extras; those can fail.
    assert codes("try:\n    from urllib3 import Thing\nexcept ImportError:\n    Thing = None\n", root=root) == []
    assert codes("try:\n    import urllib3.contrib.socks\nexcept ImportError:\n    pass\n", root=root) == []


def test_import_fallback_reads_requirements_txt(tmp_path):
    (tmp_path / "requirements.txt").write_text("# deps\n-r base.txt\nbeautifulsoup4==4.12\n")
    code = "try:\n    import bs4\nexcept (ImportError, ModuleNotFoundError):\n    raise SystemExit('pip install bs4')\n"
    assert codes(code, root=tmp_path) == ["SF306"]


# SF307 impossible-guard

def test_isinstance_repeating_annotation():
    code = '''
    def scale(values: list[float], factor: int) -> list[float]:
        if isinstance(values, list):
            return [v * factor for v in values]
        return []
    '''
    assert codes(code) == ["SF307"]


def test_none_check_on_non_optional_param():
    assert codes("def f(name: str) -> str:\n    if name is None:\n        return ''\n    return name\n") == ["SF307"]


def test_guards_that_are_allowed():
    allowed = [
        "def f(x: str | None):\n    if x is None:\n        return\n",
        "def f(x: str = None):\n    if x is None:\n        return\n",
        "def f(x: float):\n    if isinstance(x, float):\n        return x\n",          # ints are allowed too
        "def f(x: Any):\n    if isinstance(x, str):\n        return x\n",
        "def f(x: str):\n    assert isinstance(x, str)\n",                            # narrowing for a checker
        "def f(x: str):\n    if not isinstance(x, str):\n        raise TypeError(x)\n",   # loud validation
        "def f(x: str):\n    x = g(x)\n    if x is None:\n        return\n",          # rebound
        "def f(x: Alias):\n    if x is None:\n        return\n",                      # alias may be Optional
        "def f(user: User = Depends(get_user)):\n    if user is None:\n        return\n",
        "T = TypeVar('T')\ndef f(x: T):\n    if isinstance(x, T):\n        return x\n",
    ]
    for code in allowed:
        assert codes(code) == [], code


def test_hasattr_on_attribute_init_sets():
    code = '''
    class Cache:
        def __init__(self):
            self.items = {}

        def get(self, key):
            if hasattr(self, "items"):
                return self.items.get(key)

        def __repr__(self):
            return f"Cache({len(self.items) if hasattr(self, 'items') else '?'})"
    '''
    assert codes(code) == ["SF307"]  # __repr__ can run before __init__ finishes, so it's exempt


def test_hasattr_on_conditionally_set_attribute():
    code = '''
    class Cache:
        def __init__(self, warm):
            if warm:
                self.items = {}

        def get(self, key):
            if hasattr(self, "items"):
                return self.items.get(key)
    '''
    assert codes(code) == []


# SF308 mock-only-test

def test_mock_only_test(tmp_path):
    code = '''
    from unittest.mock import Mock

    def test_fetch_user():
        client = Mock()
        client.get.return_value = {"id": 1}
        response = client.get("/users/1")
        assert response == {"id": 1}
        client.get.assert_called_once_with("/users/1")
    '''
    assert codes(code, root=tmp_path) == []  # not a test file
    src = source(code, path=str(tmp_path / "tests" / "test_api.py"), root=tmp_path)
    assert [f.code for f in check(src)] == ["SF308"]


def test_tests_that_reach_real_code_are_fine(tmp_path):
    cases = [
        "def test_x():\n    client = Mock()\n    svc = Service(client)\n    svc.run()\n    client.get.assert_called_once()\n",
        "def test_x():\n    m = Mock()\n    with patch('app.client', m):\n        pass\n    assert m.called\n",
        "def test_x(service):\n    m = Mock()\n    service.client = m\n    assert service.status == m.return_value\n",
        "def test_x(monkeypatch):\n    m = Mock()\n    monkeypatch.setattr('app.c', m)\n    assert m.called\n",
        "def test_x():\n    m = Mock()\n    m()\n",  # asserts nothing
    ]
    for code in cases:
        src = source(code, path=str(tmp_path / "tests" / "test_api.py"), root=tmp_path)
        assert [f.code for f in check(src)] == [], code


def test_tests_of_a_mock_library_are_exempt(tmp_path):
    code = "def test_x():\n    m = Mock()\n    m(1)\n    m.assert_called_with(1)\n"
    src = source(code, path=str(tmp_path / "tests" / "testmock" / "test_calls.py"), root=tmp_path)
    assert check(src) == []


def test_main_block_printing_one_call_is_a_demo():
    code = 'def load(path):\n    return open(path).read()\n\n\n# Example usage\nif __name__ == "__main__":\n    print(load("app.cfg"))\n'
    assert codes(code) == ["SF601"]
    assert codes('def main():\n    pass\n\n\nif __name__ == "__main__":\n    print(main())\n') == []
