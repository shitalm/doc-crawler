#!/usr/bin/env python3
"""
Documentation Crawler - Downloads documentation websites for offline viewing.

Usage:
    python main.py <url> [options]
    
Examples:
    python main.py https://docs.python.org/3/library/
    python main.py https://fastapi.tiangolo.com --max-pages 500 --rate-limit 2.0
    python main.py https://docs.example.com -o my_docs --no-robots
    python main.py https://docs.example.com --reprocess  # Add assets to existing crawl
"""

import argparse
import http.server
import logging
import os
import re
import socketserver
import sys
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

from crawler import DocCrawler


def url_to_folder_name(url: str) -> str:
    """Convert URL to a meaningful folder name under docs/."""
    parsed = urlparse(url)
    
    # Start with domain
    domain = parsed.netloc.replace('www.', '')
    
    # Add path (cleaned up)
    path = parsed.path.strip('/')
    if path:
        # Replace slashes and special chars with underscores
        path = re.sub(r'[/\\:*?"<>|]+', '_', path)
        # Remove trailing underscores
        path = path.rstrip('_')
        folder = f"{domain}_{path}"
    else:
        folder = domain
    
    # Limit length and clean up
    folder = folder[:80]  # Reasonable max length
    folder = re.sub(r'_+', '_', folder)  # Collapse multiple underscores
    
    # Put under docs/ directory
    return f"docs/{folder}"


def setup_logging(verbose: bool = False):
    """Configure logging."""
    level = logging.DEBUG if verbose else logging.INFO
    
    # Create formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(levelname)s - %(message)s',
        datefmt='%H:%M:%S'
    )
    
    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(level)
    
    # Root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    root_logger.addHandler(console_handler)
    
    # Quiet down requests/urllib3
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('requests').setLevel(logging.WARNING)


def parse_args():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description='Download documentation websites for offline viewing.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s https://docs.python.org/3/library/
  %(prog)s https://fastapi.tiangolo.com --max-pages 500
  %(prog)s https://docs.example.com -o my_docs -r 0.5
  %(prog)s https://docs.example.com --reprocess

The crawler will:
  - Stay within the initial URL path
  - Respect robots.txt (unless --no-robots)
  - Rate limit requests to be polite
  - Download CSS, JS, and images for offline viewing
  - Save state to resume interrupted crawls
        """
    )
    
    parser.add_argument(
        'url',
        help='The documentation URL to crawl (e.g., https://docs.example.com/)'
    )
    
    parser.add_argument(
        '-o', '--output',
        default=None,
        help='Output directory (default: auto-generated from URL, e.g., "amplitude.com_docs")'
    )
    
    parser.add_argument(
        '-m', '--max-pages',
        type=int,
        default=1000,
        help='Maximum number of pages to download (default: 1000)'
    )
    
    parser.add_argument(
        '-r', '--rate-limit',
        type=float,
        default=1.0,
        help='Minimum seconds between requests to same domain (default: 1.0)'
    )
    
    parser.add_argument(
        '--no-robots',
        action='store_true',
        help='Ignore robots.txt (not recommended)'
    )
    
    parser.add_argument(
        '--user-agent',
        help='Custom User-Agent string'
    )
    
    parser.add_argument(
        '-v', '--verbose',
        action='store_true',
        help='Enable verbose/debug logging'
    )
    
    parser.add_argument(
        '--reset',
        action='store_true',
        help='Reset state and start fresh (ignores previous progress)'
    )
    
    parser.add_argument(
        '--no-assets',
        action='store_true',
        help='Skip downloading CSS, JS, and images (pages will lack styling)'
    )
    
    parser.add_argument(
        '--include-videos',
        action='store_true',
        help='Also download video files (disabled by default to save bandwidth)'
    )
    
    parser.add_argument(
        '--include-cdn',
        action='store_true',
        help='Download JS/CSS from common CDNs (jsdelivr, cdnjs, unpkg, etc.) for full offline support'
    )
    
    parser.add_argument(
        '--reprocess',
        action='store_true',
        help='Reprocess existing HTML files to download missing assets (no re-download of pages)'
    )
    
    parser.add_argument(
        '--serve',
        action='store_true',
        help='Start a local HTTP server to browse the downloaded documentation'
    )
    
    parser.add_argument(
        '--port',
        type=int,
        default=8000,
        help='Port for the local server (default: 8000)'
    )
    
    return parser.parse_args()


def serve_docs(output_dir: str, port: int):
    """Start a local HTTP server to browse the downloaded documentation."""
    docs_dir = Path(output_dir) / 'docs'
    
    if not docs_dir.exists():
        print(f"Error: Documentation directory not found: {docs_dir}")
        print("Run the crawler first to download documentation.")
        sys.exit(1)
    
    os.chdir(docs_dir)
    
    handler = http.server.SimpleHTTPRequestHandler
    
    with socketserver.TCPServer(("", port), handler) as httpd:
        url = f"http://localhost:{port}/"
        print(f"\n📚 Documentation Server")
        print(f"   Serving: {docs_dir}")
        print(f"   URL: {url}")
        print(f"\n   Press Ctrl+C to stop\n")
        
        # Try to open browser
        try:
            webbrowser.open(url)
        except Exception:
            pass
        
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n\nServer stopped.")


def main():
    """Main entry point."""
    args = parse_args()
    
    # Setup logging
    setup_logging(args.verbose)
    logger = logging.getLogger(__name__)
    
    # Generate output folder from URL if not specified
    if args.output is None and args.url:
        args.output = url_to_folder_name(args.url)
    
    # Serve mode - just start the server
    if args.serve:
        if args.output is None:
            logger.error("Please specify output directory with -o or provide the URL")
            sys.exit(1)
        serve_docs(args.output, args.port)
        return
    
    # Validate URL for crawl/reprocess modes
    if not args.url.startswith(('http://', 'https://')):
        logger.error("URL must start with http:// or https://")
        sys.exit(1)
    
    # Handle reset flag
    if args.reset:
        state_file = Path(args.output) / '.crawler_state.json'
        if state_file.exists():
            state_file.unlink()
            logger.info("Removed previous crawler state")
    
    # Create crawler
    crawler = DocCrawler(
        base_url=args.url,
        output_dir=args.output,
        max_pages=args.max_pages,
        rate_limit=args.rate_limit,
        respect_robots=not args.no_robots,
        user_agent=args.user_agent,
        download_assets=not args.no_assets,
        include_videos=args.include_videos,
        include_cdn=args.include_cdn
    )
    
    # Header
    logger.info("Documentation Crawler")
    logger.info(f"Target URL: {args.url}")
    logger.info(f"Output directory: {args.output}")
    
    if args.reprocess:
        logger.info("Mode: Reprocess (download missing assets)")
    else:
        logger.info(f"Max pages: {args.max_pages}")
        logger.info(f"Rate limit: {args.rate_limit}s")
        logger.info(f"Respect robots.txt: {not args.no_robots}")
    
    logger.info(f"Download assets: {not args.no_assets}")
    logger.info(f"Include CDN assets: {args.include_cdn}")
    logger.info("-" * 50)
    
    try:
        if args.reprocess:
            # Reprocess mode: just download assets for existing HTML files
            stats = crawler.reprocess()
            
            logger.info("-" * 50)
            logger.info("Reprocess Summary:")
            logger.info(f"  Pages reprocessed: {stats['pages_reprocessed']}")
            logger.info(f"  New assets downloaded: {stats['assets_downloaded']}")
            logger.info(f"  Total assets: {stats['total_assets']}")
            logger.info(f"  Output location: {Path(args.output).absolute()}")
        else:
            # Normal crawl mode
            stats = crawler.crawl()
            
            logger.info("-" * 50)
            logger.info("Crawl Summary:")
            logger.info(f"  Pages downloaded: {stats['downloaded']}")
            logger.info(f"  Assets downloaded: {stats.get('assets_downloaded', 0)}")
            logger.info(f"  Pages failed: {stats['failed']}")
            logger.info(f"  Pages remaining in queue: {stats['queued']}")
            logger.info(f"  Pages this session: {stats['pages_this_session']}")
            logger.info(f"  Output location: {Path(args.output).absolute()}")
            
            if stats['queued'] > 0:
                logger.info("\nNote: Queue not empty. Run again to continue downloading.")
        
    except KeyboardInterrupt:
        logger.info("\nInterrupted by user. State saved - run again to resume.")
        sys.exit(130)
    
    except Exception as e:
        logger.error(f"Crawler error: {e}", exc_info=args.verbose)
        sys.exit(1)


if __name__ == '__main__':
    main()

