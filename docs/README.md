# Docs - Website files

This is the root folder of the documentation website.

The website is built using [Jekyll](https://jekyllrb.com/).

Jekyll is a static site generator written in Ruby. It allows us to write Markdown files which will be converted to nice HTMLs.

## Deployment
The website is built and deployed automatically on every push to the main branch (`research`).

## Development

### Running locally
Install Ruby.

After you have Ruby installed, install project's dependencies:
```bash
bundle install
```

Run the Jekyll server:
```bash
bundle exec jekyll serve --host 0.0.0.0 --livereload
```

Now you can visit http://localhost:4000/reif/ (not `http`**s**) in your browser. You should see the website.

It is possible to configure SSL with Jekyll for localhost.
Check `jekyll serve --help` for `--ssl-{key,cert}` options and check
<https://claytonerrington.com/blog/securing-jekyll-with-ssl-locally/>.

> [!NOTE]
> Note the `/reif/` in the end of the local path. It mimics the path on GitHub pages.

The website will reload automatically when files are changed, thanks to the `--livereload` parameter.
