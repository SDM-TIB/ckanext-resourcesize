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

## Changelog

If you are interested in what has changed, check out the [changelog](CHANGELOG.md).

## License

`ckanext-resourcesize` is licensed under AGPL-3.0, see the [license file](LICENSE).
