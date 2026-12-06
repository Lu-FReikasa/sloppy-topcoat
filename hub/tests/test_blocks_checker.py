"""The block checker dispatches by kind (``_Walker._check_<kind>``, like the engine's
``_b_<kind>``): a kind added to the catalogue without its check method must fail here, not as an
AttributeError when a person saves a program."""

from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.blocks.program import CATALOGUE, _Walker


def test_every_catalogue_block_has_a_check_and_an_engine_step() -> None:
    for kind in CATALOGUE:
        assert callable(getattr(_Walker, f"_check_{kind}", None)), kind
        assert callable(getattr(BlockEngine, f"_b_{kind}", None)), kind
    checks = {n.removeprefix("_check_") for n in vars(_Walker) if n.startswith("_check_")}
    assert checks == set(CATALOGUE)
