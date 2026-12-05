from conftest import codes, fixed, source
from deadpan.engine import check


# DP2xx docstrings

def test_docstring_restating_name():
    assert codes('def get_user_by_id(user_id):\n    """Get the user by id."""\n    return db[user_id]\n') == ["DP201"]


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
    assert codes(code) == ["DP202"]


# DP3xx hedging

def test_swallowed_exception():
    code = '''
    def load(path):
        try:
            return open(path).read()
        except Exception as e:
            logger.warning(f"failed: {e}")
            return None
    '''
    assert codes(code) == ["DP301"]


def test_specific_or_reraising_except_is_fine():
    assert codes("try:\n    x()\nexcept KeyError:\n    pass\n") == []
    assert codes("try:\n    x()\nexcept Exception:\n    log.exception('boom')\n    raise\n") == []


def test_try_that_cannot_raise():
    assert "DP302" in codes("try:\n    value = 42\nexcept Exception:\n    value = None\n")


def test_guessing_key_spellings():
    assert codes('cid = r.get("customer_id") or r.get("customerId")\n') == ["DP303"]
    assert codes('cid = r.get("customer_id", r.get("customerId"))\n') == ["DP303"]


def test_different_keys_are_not_guessing():
    assert codes('d = env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")\n') == []


def test_production_code_checking_for_tests():
    code = "import sys\nif 'pytest' in sys.modules:\n    x = 1\n"
    assert codes(code) == ["DP304"]


def test_test_files_may_check_for_tests():
    src = source("import sys\nif 'pytest' in sys.modules:\n    x = 1\n", path="tests/test_x.py")
    assert check(src) == []


def test_alias_is_opt_in():
    code = "def fetch():\n    pass\n\nget = fetch\n"
    assert codes(code) == []
    assert codes(code, extend_select={"DP305"}) == ["DP305"]


# DP4xx naming

DP401 = {"extend_select": {"DP401"}}
DP501 = {"extend_select": {"DP501"}}


def test_generic_names_are_opt_in():
    assert codes("processed_list = []\n") == []


def test_padded_names_always_flagged():
    assert codes("processed_list = []\n", **DP401) == ["DP401"]
    assert codes("def f():\n    data2 = 1\n    return data2\n", **DP401) == ["DP401"]


def test_plain_generic_names_only_in_big_scopes():
    small = "def f(x):\n    result = x * 2\n    return result\n"
    assert codes(small, **DP401) == []
    big = "def f(x):\n    result = x\n" + "    x += 1\n" * 20 + "    return result\n"
    assert codes(big, **DP401) == ["DP401"]


def test_loop_variables_are_fine():
    assert codes("for item in items:\n    print(item)\n", **DP401) == []


def test_allowed_names_config():
    assert codes("processed_list = []\n", allowed_names={"processed_list"}, **DP401) == []


# DP5xx structure

def test_pass_through_wrapper_used_once():
    code = "def fetch(url):\n    return requests.get(url)\n\nfetch('x')\n"
    assert codes(code) == []
    assert codes(code, **DP501) == ["DP501"]


def test_wrapper_used_twice_is_reuse():
    code = "def fetch(url):\n    return requests.get(url)\n\nfetch('x')\nfetch('y')\n"
    assert codes(code, **DP501) == []


def test_one_liner_that_transforms_is_fine():
    assert codes("def area(r):\n    return 3.14159 * r * r\n\narea(2)\n", **DP501) == []


def test_single_use_constant_is_opt_in():
    code = "TIMEOUT = 30\n\ndef f():\n    return TIMEOUT\n"
    assert codes(code) == []
    assert codes(code, extend_select={"DP502"}) == ["DP502"]


# DP6xx boilerplate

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
    assert codes(code) == ["DP602"]
    assert "__main__" in fixed(code)
    assert fixed(code, strip_main=True) == "def add(a, b):\n    return a + b\n"


def test_real_entry_points_are_left_alone():
    assert codes('def main():\n    pass\n\nif __name__ == "__main__":\n    main()\n') == []
    cli = 'import sys\n\nif __name__ == "__main__":\n    print(sys.argv)\n    run(sys.argv[1])\n'
    assert codes(cli) == []


# DP7xx reuse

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
    assert codes(code) == ["DP701", "DP701"]


def test_different_constants_are_not_duplicates():
    a = "def a(p):\n    r = []\n    for x in p:\n        r.append(x.split(','))\n    r.sort()\n    return r\n"
    b = a.replace("def a", "def b").replace("','", "';'")
    assert codes(a + "\n\n" + b) == []


def test_small_functions_are_not_duplicates():
    assert codes("def a(x):\n    return x + 1\n\n\ndef b(y):\n    return y + 1\n") == []


def test_kwargs_unpacking_fingerprints():
    code = "def a(**kw):\n    x = f(**kw)\n    y = g(x, **kw)\n    z = h(y)\n    w = k(z)\n    return w\n"
    assert codes(code + "\n\n" + code.replace("def a", "def b")) == ["DP701", "DP701"]
