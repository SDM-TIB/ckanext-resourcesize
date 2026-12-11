# -*- coding: utf-8 -*-
"""Tests for the wiring of ckanext.resourcesize.plugin.

CKAN is not needed; the parts of it used by the module are replaced.
"""
import gettext
import importlib
import os
import sys
import types

import pytest

import ckanext.resourcesize
from ckanext.resourcesize import lookup


class DefaultTranslation(object):
    """The defaults of ckan.lib.plugins.DefaultTranslation (the same in CKAN 2.9 and 2.10)."""

    def i18n_directory(self):
        module = sys.modules['.'.join(self.__module__.split('.')[:3])]
        return os.path.join(os.path.dirname(module.__file__), 'i18n')

    def i18n_locales(self):
        directory = self.i18n_directory()
        return [d for d in os.listdir(directory) if os.path.isdir(os.path.join(directory, d))]

    def i18n_domain(self):
        return 'ckanext-{name}'.format(name=self.name)


@pytest.fixture
def plugin(monkeypatch):
    plugins = types.ModuleType('ckan.plugins')
    plugins.SingletonPlugin = type('SingletonPlugin', (object,), {})
    plugins.implements = lambda *args, **kwargs: None
    plugins.IResourceController = object
    plugins.IClick = object
    plugins.IConfigurer = object
    plugins.ITranslation = object
    toolkit = types.ModuleType('ckan.plugins.toolkit')
    toolkit.registered = []
    toolkit.add_template_directory = lambda config, path: toolkit.registered.append(('templates', path))
    toolkit.add_resource = lambda path, name: toolkit.registered.append(('resource', path, name))
    plugins.toolkit = toolkit
    lib_plugins = types.ModuleType('ckan.lib.plugins')
    lib_plugins.DefaultTranslation = DefaultTranslation
    ckan_lib = types.ModuleType('ckan.lib')
    ckan_lib.plugins = lib_plugins
    ckan = types.ModuleType('ckan')
    ckan.plugins, ckan.lib = plugins, ckan_lib
    for name, module in (('ckan', ckan), ('ckan.plugins', plugins), ('ckan.plugins.toolkit', toolkit),
                         ('ckan.lib', ckan_lib), ('ckan.lib.plugins', lib_plugins)):
        monkeypatch.setitem(sys.modules, name, module)
    cli = types.ModuleType('ckanext.resourcesize.cli')
    cli.get_commands = lambda: ['the-command-group']
    monkeypatch.setitem(sys.modules, 'ckanext.resourcesize.cli', cli)
    monkeypatch.setattr(ckanext.resourcesize, 'cli', cli, raising=False)  # also if imported before
    sys.modules.pop('ckanext.resourcesize.plugin', None)
    module = importlib.import_module('ckanext.resourcesize.plugin')
    instance = module.ResourceSizePlugin()
    instance.name = 'resource_size'  # CKAN sets the name of the plugin, i.e., the name of the entry point
    yield instance
    sys.modules.pop('ckanext.resourcesize.plugin', None)


def test_the_command_group_is_provided(plugin):
    assert plugin.get_commands() == ['the-command-group']


def test_templates_and_assets_are_registered(plugin):
    plugin.update_config({})
    toolkit = sys.modules['ckan.plugins.toolkit']
    assert toolkit.registered == [('templates', 'templates'), ('resource', 'static', 'ckanext-resourcesize')]


def test_the_catalogs_of_the_extension_are_found_and_used(plugin):
    domain, directory = plugin.i18n_domain(), plugin.i18n_directory()
    assert plugin.i18n_locales() == ['de']
    for locale in plugin.i18n_locales():
        catalog = os.path.join(directory, locale, 'LC_MESSAGES', domain + '.mo')
        assert os.path.isfile(catalog), catalog
    with open(os.path.join(directory, 'de', 'LC_MESSAGES', domain + '.mo'), 'rb') as f:
        assert gettext.GNUTranslations(f).gettext('Total size') == 'Gesamtgröße'


def test_the_default_domain_would_not_find_the_catalogs(plugin):
    # Why i18n_domain is overridden: the default is derived from the name of the entry point
    default = DefaultTranslation.i18n_domain(plugin)
    assert default == 'ckanext-resource_size'
    assert not os.path.exists(os.path.join(plugin.i18n_directory(), 'de', 'LC_MESSAGES', default + '.mo'))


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
