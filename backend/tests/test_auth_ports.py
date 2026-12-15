import importlib
import inspect

from app.auth import models, ports


def test_every_port_has_a_contract_docstring():
    protocols = [obj for _, obj in inspect.getmembers(ports, inspect.isclass)
                 if getattr(obj, "_is_protocol", False) and obj.__module__ == ports.__name__]
    assert len(protocols) >= 9
    for proto in protocols:
        assert (proto.__doc__ or "").strip(), f"{proto.__name__} needs a docstring"


def test_models_import_and_defaults():
    importlib.reload(models)
    user = models.User(id="u1", email="a@b.c", display_name="A", persona_id="p")
    assert user.password_hash is None and user.disabled is False
    assert models.Recipient(user_id="u1", email="a@b.c").display_name == ""
