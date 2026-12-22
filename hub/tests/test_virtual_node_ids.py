"""Every virtual node of the hub has its own id (live 2026-12-20: the knowledge base took the id of
the Sheets, and from 2026-12-18 every sheets.* call went to the knowledge base and was refused)."""

from topcoat_hub.github_access import GITHUB_NODE_ID
from topcoat_hub.identity import IDENTITY_NODE_ID
from topcoat_hub.inventory import INVENTORY_NODE_ID
from topcoat_hub.kb_tools import KB_NODE_ID
from topcoat_hub.knowledge import KNOWLEDGE_NODE_ID
from topcoat_hub.message_tools import MESSAGES_NODE_ID
from topcoat_hub.model_downloads import MODELS_NODE_ID
from topcoat_hub.project_tools import PROJECT_NODE_ID
from topcoat_hub.sheet_tools import SHEETS_NODE_ID
from topcoat_hub.topcoat_self import TOPCOAT_NODE_ID
from topcoat_hub.wiki_tools import WIKI_NODE_ID

IDS = {
    "knowledge": KNOWLEDGE_NODE_ID,
    "inventory": INVENTORY_NODE_ID,
    "identity": IDENTITY_NODE_ID,
    "topcoat": TOPCOAT_NODE_ID,
    "github": GITHUB_NODE_ID,
    "project": PROJECT_NODE_ID,
    "messages": MESSAGES_NODE_ID,
    "models": MODELS_NODE_ID,
    "wiki": WIKI_NODE_ID,
    "kb": KB_NODE_ID,
    "sheets": SHEETS_NODE_ID,
}


def test_every_virtual_node_has_an_id_of_its_own() -> None:
    assert len(set(IDS.values())) == len(IDS), IDS
