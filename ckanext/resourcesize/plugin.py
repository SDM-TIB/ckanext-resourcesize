import ckan.plugins as p
import ckan.plugins.toolkit as toolkit
from ckan.lib.plugins import DefaultTranslation
from ckanext.resourcesize import cli, lookup


class ResourceSizePlugin(p.SingletonPlugin, DefaultTranslation):
    """Determines the size of linked resources."""
    p.implements(p.IConfigurer, inherit=True)
    p.implements(p.IResourceController, inherit=True)
    p.implements(p.IClick)
    p.implements(p.ITranslation)

    # IConfigurer
    def update_config(self, config_):
        toolkit.add_template_directory(config_, 'templates')
        toolkit.add_resource('static', 'ckanext-resourcesize')

    # ITranslation
    def i18n_domain(self):
        # By default, it is 'ckanext-' and the name of the plugin, which is
        # resource_size, but the catalogs are named after the extension.
        return 'ckanext-resourcesize'

    # IClick
    def get_commands(self):
        return cli.get_commands()

    # IResourceController
    # CKAN 2.10 renamed the methods of the interface; CKAN 2.9 only knows the
    # old names. CKAN only calls the names it knows, so both can be defined.
    def before_resource_create(self, context, resource):
        lookup.update_size_before_save(resource)

    def before_resource_update(self, context, current, resource):
        lookup.update_size_before_save(resource, current)

    before_create = before_resource_create
    before_update = before_resource_update
