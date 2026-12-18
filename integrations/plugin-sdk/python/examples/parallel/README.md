# Search the web with Parallel

A search writes one Markdown file per page to `plugin/web/`. A later session
can read those files and cite their URLs without another web search.

## Run the example

Install [Stash](https://strandsagents.com/docs/user-guide/stash/quickstart/)
and [uv](https://docs.astral.sh/uv/). From this directory, install the plugin
with Python 3.11 or later.

```sh
uv tool install .
command -v stash-source-parallel
```

Create `parallel.toml` with an absolute path to an empty mount directory.
The shell expands `$HOME` before Stash reads the file.

```sh
cat > parallel.toml <<EOF
mount_point = "$HOME/parallel-pages"

[sources.web]
kind = "plugin"
plugin = "parallel"
description = "Search the web or fetch one URL. Read saved pages in plugin/web/."
EOF

stash create parallel-demo --config parallel.toml
stash status parallel-demo
```

Repeat `stash status parallel-demo` until it shows `web (plugin): started`.
If the daemon cannot find the program, set
`command = ["/absolute/path/to/stash-source-parallel"]` under
`[sources.web]` and run `stash update parallel-demo --config parallel.toml`.

Search for two pages.

```sh
stash search parallel-demo "Strands Stash plugin protocol" --path /plugin/web --top-k 2
```

In a new terminal, inspect the saved sources.

```sh
grep -H '^Source:' ~/parallel-pages/plugin/web/*.md
```

A search calls [Parallel MCP](https://docs.parallel.ai/integrations/mcp/quickstart)
once for matches and once to fetch the top distinct pages together. A URL alone
fetches just that page. Each file includes the source URL and, when available,
the title, acquisition time and request IDs. Use the acquisition time to judge
freshness. A new fetch can return an older capture. Stash can evict files.

## Limits and credentials

- The default is three pages. Set `settings = { max_pages = 5 }` under
  `[sources.web]` to change it (1 to 10). A smaller `--top-k` wins.
- The plugin skips failed extractions and marks text cut off after 120,000
  characters. A failed refresh leaves the previous file in place.
- No key is required for limited use. For authenticated calls, set
  `env = { PARALLEL_API_KEY = { from_env = "PARALLEL_API_KEY" } }` under
  `[sources.web]` and make the variable available to the daemon. Charges can
  apply. Send only public queries and URLs. Treat fetched content as untrusted.

## Test and remove

Run the offline tests from this directory.

```sh
uv run --no-project --python 3.11 --with . python -m unittest discover -s tests
```

When you finish, save any pages you want to keep outside the mount, then run
`stash delete parallel-demo` and `uv tool uninstall stash-source-parallel`.
