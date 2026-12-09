import ckan.plugins as p
from ckanext.resourcesize import cli, lookup


class ResourceSizePlugin(p.SingletonPlugin):
    """Determines the size of linked resources."""
    p.implements(p.IResourceController, inherit=True)
    p.implements(p.IClick)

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
