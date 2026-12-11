[![License: AGPL v3](https://img.shields.io/github/license/SDM-TIB/ckanext-resourcesize?color=blue)](LICENSE)

[![CKAN](https://img.shields.io/badge/ckan-2.10-orange.svg?style=flat-square)](https://github.com/ckan/ckan/tree/2.10) [![CKAN](https://img.shields.io/badge/ckan-2.9-orange.svg?style=flat-square)](https://github.com/ckan/ckan/tree/2.9)

# Resource Size

`ckanext-resourcesize` is a CKAN extension that shows the size of the resources as well as the total size of a
dataset on the page of the dataset.
CKAN stores the size of files that are uploaded, but not of resources that only link to a file somewhere else.
This extension determines the size of linked resources and fills in the size. 

## Installation

As usual for CKAN extensions, you can install `ckanext-resourcesize` as follows:

```bash
git clone git@github.com:SDM-TIB/ckanext-resourcesize.git
pip install -e ./ckanext-resourcesize
pip install -r ./ckanext-resourcesize/requirements.txt
```

After installing the plugin, add `resource_size` to the plugins in your `ckan.ini`.

> [!NOTE]
> If you have `ckanext-scheming` installed or if you are using another extension for theming your instance,
> you have to mention `resource_size` before the scheming and/or theme extension in your `ckan.ini`.
> Otherwise they may override the changes of the resource size plugin.

## Configuration Options

- `ckanext.resourcesize.stream_fallback` count the bytes of the file by streaming it if the `HEAD` request does not provide the size
  - Default: `false`; the size is left blank if the `HEAD` request does not provide it
- `ckanext.resourcesize.timeout` seconds to wait for connecting to/reading from a server
  - Default: `5`
- `ckanext.resourcesize.total_timeout` seconds the whole lookup, including streaming, may take
  - Default: `15`
- `ckanext.resourcesize.max_bytes` give up counting the bytes of a stream after this many bytes (only used with `ckanext.resourcesize.stream_fallback`)
  - Default: `1073741824` (1 GiB)
- `ckanext.resourcesize.allow_private_hosts` also request URLs pointing to non-public addresses
  - Default: `false`

## Usage

Whenever a resource that links to an `http(s)` URL is created or updated, the size of the linked file is determined
and stored in the `size` field of the resource:

1. A `HEAD` request is sent and the `Content-Length` header is used.
2. Only if the stream fallback is enabled (it is **disabled by default**, see `ckanext.resourcesize.stream_fallback`)
   and `HEAD` did not provide a size (or is not supported), the file is requested and the bytes are counted while
   streaming. Nothing is stored on disk and only a small chunk (64 KiB) is held in memory at a time.
3. If this is disabled or fails as well, the size is left blank.

Only resources that are links are handled: uploaded files (CKAN determines their size itself) and, e.g., resources
of the DataStore are not touched.
A size that has been entered manually is never overwritten.
If the URL of a resource is changed, its size is determined again; if that is not possible, the old (now outdated)
size is removed.
Looking up the size never prevents a resource from being saved.
Datasets created via `package_create` with resources included in the request do not trigger the lookup.

Many servers do not report the size in response to a `HEAD` request.
Counting the bytes is the only way to find out the size of such files, but it means downloading them (without
storing them) while the user waits for the resource to be saved, so it is disabled by default.
You might want to enable it only for the periodic job described below (`--stream-fallback`).

Since users provide the URLs, only public addresses are requested (including redirects), so that the CKAN server
cannot be used to probe internal services.
Set `ckanext.resourcesize.allow_private_hosts` only if resources are hosted on your internal network.

The size is stored in the `size` field (in bytes) of the resource and is, therefore, also available in the API.

## Displaying the Size

The plugin shows the size on the page of a dataset by extending two snippets of CKAN:

- `package/snippets/resource_item.html`: the size of each resource is shown next to its title, e.g., `12.3 MiB`.
  This is done for all resources with a known size, i.e., for linked resources as well as for uploaded files.
- `package/snippets/resources_list.html`: the total size of the dataset, i.e., the sum of the sizes of all of its
  resources, is shown in the heading of the resource list, e.g., `Data and Resources Total size: 1.2 GiB`.
  If the size of some of the resources is unknown, the total is only a lower bound, which is marked with a leading `≥`.

Nothing is shown for a resource whose size is unknown, and no total is shown if the size of none of the resources is
known.
The sizes are formatted by the CKAN helper `h.localised_filesize` in binary units (`512 bytes`, `3.4 KiB`, `1.2 GiB`,
etc.) using the number format of the language of the user.
You can use it in your own templates as well, e.g., `h.localised_filesize(res.size)`.
The size is not shown on the page of an individual resource or in the search results (CKAN itself does not show it
there either).

The heading of the resource list is not part of a template block that a plugin could extend.
Hence, the total size is rendered in front of the list and moved into the heading by a few lines of JavaScript.
If JavaScript is not available (or blocked, e.g., by a Content Security Policy), the total size is shown above the
list instead.

The style is defined in `static/css/resource_size.css`, which is provided as the web asset
`ckanext-resourcesize/resource-size-css`.
It is only included in pages on which a size is shown.
The size of a resource has the CSS class `resource-size` and the total size of the dataset the class `dataset-size`,
so you can adjust their appearance in your theme.
The label "Total size" is translatable; a German translation is included.

The templates use `{% ckan_extends %}`, so they can be combined with other customizations of the same snippets as long
as these use `{% ckan_extends %}` as well.
If a theme or another plugin replaces the snippets completely, the template of the plugin that is listed first in
`ckan.plugins` is used.
In that case, list `resource_size` before the other plugin and make sure that its snippets contain the blocks
`resource_item_title` and `resource_list`, as the ones of CKAN do.
If no size is shown at all, check the order of the plugins first.

## Updating the Sizes Regularly

The command `resourcesize update` determines the size of linked resources that have none yet.
This is useful for resources that existed before the plugin was enabled, for resources whose size could not be
determined when they were saved (e.g., because the server was down), and for datasets created via the API with
resources included.
It can be run regularly, e.g., by a cron job of the CKAN user:

```bash
# every night at 3:00 (flock prevents overlapping runs)
0 3 * * * flock -n /tmp/ckan-resource-sizes.lock /usr/lib/ckan/default/bin/ckan -c /etc/ckan/default/ckan.ini resourcesize update
# on Sundays, also check whether the size of the files changed
0 4 * * 0 flock -n /tmp/ckan-resource-sizes.lock /usr/lib/ckan/default/bin/ckan -c /etc/ckan/default/ckan.ini resourcesize update --all
```

The command follows the `ckanext.resourcesize.stream_fallback` setting; use `--stream-fallback` or
`--no-stream-fallback` to override it for a run, e.g., to count the bytes only in the nightly job but not when
resources are saved.
The command prints a one-line summary and exits with a non-zero status if a dataset could not be updated.
Use `--dry-run` to see what would change, `-v` to see every resource (and why a size is unknown),
`-p <dataset id or name>` to restrict it to certain datasets, and `ckan resourcesize update --help` for the timeouts
(they are more generous than for the lookup when saving a resource).
If the size of a file cannot be determined, the stored size is left untouched.

Datasets are updated like on a regular edit by the site user, i.e., the search index is updated and the modification
date of a dataset changes when the size of one of its resources changed.

## Changelog

If you are interested in what has changed, check out the [changelog](CHANGELOG.md).

## License

`ckanext-resourcesize` is licensed under AGPL-3.0, see the [license file](LICENSE).

## Development

The tests do not need CKAN:

```bash
pip install pytest
python3 -m pytest
```

The translations can be managed with the `Makefile` (`make extract`, `make update`, and `make compile`).
However, CKAN and its dependencies must be installed in the same environment for the commands to work.
