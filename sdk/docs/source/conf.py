# Copyright (c) 2026 the Eclipse BaSyx Authors
#
# This program and the accompanying materials are made available under the terms of the MIT License, available in
# the LICENSE file of this project.
#
# SPDX-License-Identifier: MIT

# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

# -- Path setup --------------------------------------------------------------

# If extensions (or modules to document with autodoc) are in another directory,
# add these directories to sys.path here. If the directory is relative to the
# documentation root, use os.path.abspath to make it absolute, like shown here.
#
import datetime
import os
import sys

sys.path.insert(0, os.path.abspath("../.."))
from basyx.aas import __version__

# -- Project information -----------------------------------------------------

project = "Eclipse BaSyx Python SDK"
project_copyright = str(datetime.datetime.now().year) + ", the Eclipse BaSyx Authors"
author = "The Eclipse BaSyx Authors"

# The full version, including alpha/beta/rc tags
release = __version__


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.coverage",
    "sphinx.ext.intersphinx",
    "sphinx_rtd_theme",
    "sphinxarg.ext",
]

# Add any paths that contain templates here, relative to this directory.
templates_path = []

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = []

# Don't prepend the name of the current module to all classes.
add_module_names = False

# Keep class members (methods, attributes) OUT of the global TOC / sidebar.
# Still render on the page just dont clutter / leak into navigation or TOC.
toc_object_entries = False

# Autodoc defaults: document all public members, including undocumented
# ones (they are referenced elsewhere), and preserve source order
autodoc_default_options = {
    "members": True,
    "member-order": "bysource",  # alphabetic ordering can break logical grouping of source files
    "undoc-members": True,
}

# Mapping for correctly linking other module documentations.
intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "dateutil": ("https://dateutil.readthedocs.io/en/stable/", None),
    "lxml": ("https://lxml.de/apidoc/", None),
}


def on_missing_reference(app, env, node, contnode):
    path = node["reftarget"].split(".")
    # TODO: pyecma376_2 doesn't have a documentation we can link to, so suppress missing reference warnings.
    #  see: https://github.com/rwth-iat/PyECMA376-2/issues/3
    if path[0] == "pyecma376_2":
        return contnode
    return None


def setup(app):
    app.connect("missing-reference", on_missing_reference)


# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
html_theme = "sphinx_rtd_theme"

html_theme_options = {
    "collapse_navigation": True,  # collapse inactive sections (otherwise navbar can get cluttered fast)
    "navigation_depth": 4,  # base and xml use H2
    "titles_only": False,
}

# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path = ["_static"]

# Fix white-space wrapping in tables.
# See https://github.com/readthedocs/sphinx_rtd_theme/issues/1505
# Once fixed, this can be removed and '_static' can be removed from html_static_path.
html_style = "custom.css"

# Configuration of the 'Edit on GitHub' button at the top right.
html_context = {
    "display_github": True,
    "github_user": "eclipse-basyx",
    "github_repo": "basyx-python-sdk",
    "github_version": release,
    "conf_py_path": "/docs/source/",
}
