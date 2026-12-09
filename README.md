[![License: AGPL v3](https://img.shields.io/github/license/SDM-TIB/ckanext-resourcesize?color=blue)](LICENSE)

[![CKAN](https://img.shields.io/badge/ckan-2.10-orange.svg?style=flat-square)](https://github.com/ckan/ckan/tree/2.10) [![CKAN](https://img.shields.io/badge/ckan-2.9-orange.svg?style=flat-square)](https://github.com/ckan/ckan/tree/2.9)

# Resource Size

`ckanext-resourcesize` is a CKAN extension that determines the size of linked resources.
CKAN stores the size of files that are uploaded, but not of resources that only link to a file somewhere else.
This extension fills in the size of the latter, so that it can be displayed together with the resource.

## Installation

As usual for CKAN extensions, you can install `ckanext-resourcesize` as follows:

```bash
git clone git@github.com:SDM-TIB/ckanext-resourcesize.git
pip install -e ./ckanext-resourcesize
pip install -r ./ckanext-resourcesize/requirements.txt
```

After installing the plugin, add `resource_size` to the plugins in your `ckan.ini`.

## Configuration Options

- `ckanext.resourcesize.timeout` seconds to wait for connecting to/reading from a server
  - Default: `5`
- `ckanext.resourcesize.total_timeout` seconds the whole lookup, including streaming, may take
  - Default: `15`
- `ckanext.resourcesize.max_bytes` give up counting the bytes of a stream after this many bytes
  - Default: `1073741824` (1 GiB)
- `ckanext.resourcesize.allow_private_hosts` also request URLs pointing to non-public addresses
  - Default: `false`

## Usage

Whenever a resource that links to an `http(s)` URL is created or updated, the size of the linked file is determined
and stored in the `size` field of the resource:

1. A `HEAD` request is sent and the `Content-Length` header is used.
2. If that does not provide a size (or `HEAD` is not supported), the file is requested and the bytes are counted while
   streaming. Nothing is stored on disk and only a small chunk (64 KiB) is held in memory at a time.
3. If this fails as well, the size is left blank.

Only resources that are links are handled: uploaded files (CKAN determines their size itself) and, e.g., resources
of the DataStore are not touched.
A size that has been entered manually is never overwritten.
If the URL of a resource is changed, its size is determined again; if that is not possible, the old (now outdated)
size is removed.
Looking up the size never prevents a resource from being saved.
Datasets created via `package_create` with resources included in the request do not trigger the lookup.

Since users provide the URLs, only public addresses are requested (including redirects), so that the CKAN server
cannot be used to probe internal services.
Set `ckanext.resourcesize.allow_private_hosts` only if resources are hosted on your internal network.

The size is available as `size` (in bytes) in the resource dictionaries, e.g., in the API and in templates.
In a template, you can format it with `h.localised_filesize(res.size)`.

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
