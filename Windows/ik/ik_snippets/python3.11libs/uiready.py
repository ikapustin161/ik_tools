# ik_snippets: once the UI is up, the Tab menu tools of the Snippets Library follow the library
# (see ik_snippets/tabmenu.py). Houdini runs every uiready.py on its path, so this one does not
# stand in the way of the others.
try:
    import hdefereval
    from ik_snippets import tabmenu as _ik_snippets_tabmenu

    hdefereval.executeDeferred(_ik_snippets_tabmenu.sync)
except Exception:
    pass
