# Site ZIP Check

Run this before handing a static site ZIP to a client or uploading it to a host. It finds broken internal page links, missing local images and linked assets, and missing HTML anchor targets. It works offline with Python 3.10+ and no dependencies. ZIP contents are not extracted or executed.

## Use

    python3 site_zip_check.py export.zip
    python3 site_zip_check.py export.zip --root dist --json

Exit codes: **0** clean; **1** findings; **2** input error. Text findings include source file, line and reference. JSON reports the same data for CI. For a ZIP with a single wrapper directory containing an `index.html`, the wrapper is detected automatically. Use `--root` for other layouts.

### Scope

The checker evaluates static HTML references, anchors, directory `index.html`, `srcset`, stylesheets linked from HTML, and paths with URL queries or percent encoding. It does not check external URLs, inline/CSS dependencies, routing rewrites, dynamic JavaScript or image decode quality. It rejects nonportable or duplicate ZIP paths; ZIP and HTML sizes are bounded. Export HTML as UTF-8.

### Development

    python3 -m unittest -v

Suggestions and reproducible bug reports are welcome. For examples, use a small synthetic archive that does not contain private or client files.

[MIT License](LICENSE)
