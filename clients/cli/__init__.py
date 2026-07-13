"""The thin text client.

`clients/cli/show.py` renders a bundle as TEXT over the same core the web client uses
(`annotated_diff.view.build_view`). It owns pixels — here, glyphs and ANSI escapes — and
nothing else: no diff parsing, no annotation logic, no line-number arithmetic.
"""
