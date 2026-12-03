# PyInstaller hook for sme_sim_common (found through the pyinstaller40 "hook-dirs" entry point).
# Mirrors what sme-bac-sim v0.4.0 packaging/sme-bacnet-sim.spec listed by hand for the web stack.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

# copy_metadata bundles the dist-info directory, which carries sme-sim-common's own LICENSE
# (dist-info/licenses/LICENSE) into the product executable.
datas = collect_data_files("sme_sim_common", includes=["static/**/*"]) + copy_metadata("sme-sim-common")

hiddenimports = collect_submodules("uvicorn") + [
    "multipart",
    "python_multipart",
    "yaml",
    "h11",
    "websockets",
    "httptools",
]

# MCP support (sme-sim-common[mcp]) is optional: bundle the SDK only when the product's build env has it.
try:
    import mcp  # noqa: F401
except ImportError:
    pass
else:
    # mcp.cli needs the optional typer; products never run it.
    hiddenimports += collect_submodules("mcp", filter=lambda n: not n.startswith("mcp.cli")) + collect_submodules(
        "mcp_types")
    datas += copy_metadata("mcp") + copy_metadata("mcp-types")
