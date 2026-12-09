# -*- coding: utf-8 -*-
"""Tests for the wiring of ckanext.resourcesize.plugin.

CKAN is not needed; the parts of it used by the module are replaced.
"""
import importlib
import sys
import types

import pytest

import ckanext.resourcesize
from ckanext.resourcesize import lookup


@pytest.fixture
def plugin(monkeypatch):
    plugins = types.ModuleType('ckan.plugins')
    plugins.SingletonPlugin = object
    plugins.implements = lambda *args, **kwargs: None
    plugins.IResourceController = object
    plugins.IClick = object
    ckan = types.ModuleType('ckan')
    ckan.plugins = plugins
    monkeypatch.setitem(sys.modules, 'ckan', ckan)
    monkeypatch.setitem(sys.modules, 'ckan.plugins', plugins)
    cli = types.ModuleType('ckanext.resourcesize.cli')
    cli.get_commands = lambda: ['the-command-group']
    monkeypatch.setitem(sys.modules, 'ckanext.resourcesize.cli', cli)
    monkeypatch.setattr(ckanext.resourcesize, 'cli', cli, raising=False)  # also if imported before
    sys.modules.pop('ckanext.resourcesize.plugin', None)
    module = importlib.import_module('ckanext.resourcesize.plugin')
    yield module.ResourceSizePlugin()
    sys.modules.pop('ckanext.resourcesize.plugin', None)


def test_the_command_group_is_provided(plugin):
    assert plugin.get_commands() == ['the-command-group']


@pytest.fixture
def remote(monkeypatch):
    """Let every URL have 42 bytes and record the URLs that were requested."""
    requested = []
    monkeypatch.setattr(lookup, 'get_options', lambda: {})
    monkeypatch.setattr(lookup, 'get_remote_size', lambda url, **kwargs: requested.append(url) or 42)
    return requested


# CKAN 2.9 calls the first name, CKAN 2.10 the second one
@pytest.mark.parametrize('hook', ['before_create', 'before_resource_create'])
def test_new_resources_get_their_size(plugin, remote, hook):
    resource = {'url': 'https://example.org/data.csv', 'url_type': ''}
    getattr(plugin, hook)({}, resource)
    assert resource['size'] == 42
    assert remote == ['https://example.org/data.csv']


@pytest.mark.parametrize('hook', ['before_update', 'before_resource_update'])
def test_updated_resources_are_compared_to_the_current_ones(plugin, remote, hook):
    current = {'url': 'https://example.org/data.csv', 'size': 7}

    unchanged = {'url': 'https://example.org/data.csv'}  # the form does not submit the size
    getattr(plugin, hook)({}, current, unchanged)
    assert unchanged['size'] == 7 and remote == []

    moved = {'url': 'https://example.org/other.csv', 'size': 7}
    getattr(plugin, hook)({}, current, moved)
    assert moved['size'] == 42 and remote == ['https://example.org/other.csv']
