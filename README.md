# Documentation Crawler

A Python tool that downloads documentation websites for offline viewing. Creates a fully functional local copy with styling, images, and navigation intact.

## Features

- **Offline Documentation** - Download entire documentation sites for offline reading
- **Preserves Styling** - Downloads CSS, JavaScript, images, and fonts
- **CDN Support** - Optionally downloads assets from common CDNs (jsdelivr, cdnjs, unpkg)
- **Well-Behaved** - Rate limiting, robots.txt compliance, configurable delays
- **Resumable** - Tracks progress and can resume interrupted crawls
- **Local Server** - Built-in HTTP server to browse downloaded docs

## Installation

```bash
# Clone the repository
git clone <repo-url>
cd crawler

# Install dependencies
pip install -r requirements.txt
```

## Quick Start

```bash
# Download documentation
python main.py https://docs.example.com

# Browse offline
python main.py https://docs.example.com --serve
```

### Using CLI Scripts

```bash
# Add bin to PATH (optional)
export PATH="$PATH:$(pwd)/bin"

# Crawl
bin/crawl https://docs.example.com

# Serve
bin/serve https://docs.example.com
```

## Usage

### Download Documentation

```bash
# Basic crawl
python main.py https://docs.python.org/3/

# With options
python main.py https://amplitude.com/docs \
    --max-pages 500 \
    --rate-limit 0.5 \
    --include-cdn
```

### Browse Offline

```bash
# Start local server (opens browser automatically)
python main.py https://amplitude.com/docs --serve

# Custom port
python main.py https://amplitude.com/docs --serve --port 3000
```

### Resume Interrupted Crawl

```bash
# Just run the same command again - it will resume where it left off
python main.py https://docs.example.com
```

### Re-download with Fresh Start

```bash
python main.py https://docs.example.com --reset
```

### Download Missing Assets

```bash
# Reprocess existing HTML to download CSS/JS/images
python main.py https://docs.example.com --reprocess --include-cdn
```

## Command Line Options

| Option | Description |
|--------|-------------|
| `url` | Documentation URL to crawl |
| `-o, --output` | Output directory (default: auto-generated from URL) |
| `-m, --max-pages` | Maximum pages to download (default: 1000) |
| `-r, --rate-limit` | Seconds between requests (default: 1.0) |
| `--no-robots` | Ignore robots.txt (not recommended) |
| `--no-assets` | Skip downloading CSS, JS, and images |
| `--include-cdn` | Download assets from CDNs (jsdelivr, cdnjs, etc.) |
| `--include-videos` | Also download video files |
| `--reset` | Start fresh, ignoring previous progress |
| `--reprocess` | Reprocess existing files to download missing assets |
| `--serve` | Start local HTTP server to browse docs |
| `--port` | Port for local server (default: 8000) |
| `-v, --verbose` | Enable debug logging |

## Output Structure

```
docs/
└── amplitude.com_docs/
    ├── .crawler_state.json    # Progress tracking
    └── docs/
        ├── index.html
        ├── get-started/
        │   └── index.html
        ├── css/
        │   └── site.css
        ├── js/
        │   └── site.js
        └── _cdn/              # CDN assets (if --include-cdn)
            └── cdn.jsdelivr.net/
                └── ...
```

## Examples

### Download Python Documentation

```bash
python main.py https://docs.python.org/3/library/ --max-pages 2000
python main.py https://docs.python.org/3/library/ --serve
```

### Download FastAPI Docs with CDN Assets

```bash
python main.py https://fastapi.tiangolo.com --include-cdn
python main.py https://fastapi.tiangolo.com --serve
```

### Fast Crawl (Less Polite)

```bash
python main.py https://docs.example.com -r 0.2 --max-pages 500
```

## How It Works

1. **Crawl** - Starting from the seed URL, discovers and downloads HTML pages
2. **Extract Assets** - Parses HTML/CSS for linked resources (stylesheets, scripts, images, fonts)
3. **Download Assets** - Fetches CSS, JS, images, and optionally CDN resources
4. **Rewrite URLs** - Updates HTML to use local file paths
5. **Save State** - Tracks progress for resumable downloads

## Limitations

- Only downloads from the same domain (plus optional CDN domains)
- Some JavaScript-heavy sites may not work fully offline
- Search functionality typically won't work offline
- External API calls won't work offline

## License

MIT

