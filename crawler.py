"""
Crawler module - main crawling logic and URL discovery.
Orchestrates downloading and storage with URL extraction.
"""

import logging
import re
import signal
import sys
from pathlib import Path
from urllib.parse import urlparse, urljoin, urldefrag
from typing import Optional, Set, List, Tuple
from datetime import datetime

from bs4 import BeautifulSoup

from downloader import Downloader, DownloadResult
from storage import CrawlerState, PageStorage

logger = logging.getLogger(__name__)


class URLFilter:
    """Filters URLs to stay within documentation scope."""
    
    # File extensions to skip for page crawling (but assets handled separately)
    SKIP_EXTENSIONS = {
        '.zip', '.tar', '.gz', '.bz2', '.7z', '.rar',
        '.pdf', '.doc', '.docx', '.xls', '.xlsx',
        '.exe', '.dmg', '.pkg', '.deb', '.rpm',
        '.mp3', '.mp4', '.avi', '.mov', '.wmv',
    }
    
    # Patterns to skip
    SKIP_PATTERNS = [
        r'/api/',  # API endpoints
        r'/search',  # Search pages
        r'[?&](utm_|ref=|source=)',  # Tracking params
        r'#',  # Fragments (handled separately)
        r'mailto:',
        r'javascript:',
        r'tel:',
    ]
    
    def __init__(self, base_url: str, allowed_domains: Optional[Set[str]] = None):
        self.base_url = base_url
        parsed = urlparse(base_url)
        self.base_domain = parsed.netloc
        self.base_path = parsed.path.rstrip('/')
        self.allowed_domains = allowed_domains or {self.base_domain}
        
        # Compile patterns
        self.skip_patterns = [re.compile(p, re.IGNORECASE) for p in self.SKIP_PATTERNS]
    
    def is_valid(self, url: str) -> bool:
        """Check if URL should be crawled."""
        # Remove fragment
        url, _ = urldefrag(url)
        
        if not url:
            return False
        
        parsed = urlparse(url)
        
        # Must be http(s)
        if parsed.scheme not in ('http', 'https'):
            return False
        
        # Must be in allowed domains
        if parsed.netloc not in self.allowed_domains:
            return False
        
        # Check path starts with base path (stay within docs)
        if self.base_path and not parsed.path.startswith(self.base_path):
            return False
        
        # Skip certain extensions
        path_lower = parsed.path.lower()
        for ext in self.SKIP_EXTENSIONS:
            if path_lower.endswith(ext):
                return False
        
        # Skip matching patterns
        full_url = url.lower()
        for pattern in self.skip_patterns:
            if pattern.search(full_url):
                return False
        
        return True
    
    def normalize(self, url: str) -> str:
        """Normalize URL for deduplication."""
        # Remove fragment
        url, _ = urldefrag(url)
        
        # Parse and reconstruct
        parsed = urlparse(url)
        
        # Normalize path
        path = parsed.path.rstrip('/') or '/'
        
        # Reconstruct without fragment
        normalized = f"{parsed.scheme}://{parsed.netloc}{path}"
        if parsed.query:
            normalized += f"?{parsed.query}"
        
        return normalized


class CSSAssetExtractor:
    """Extracts asset URLs (fonts, images) from CSS content."""
    
    # Regex to find url() references in CSS
    URL_PATTERN = re.compile(r'url\(["\']?([^"\'()]+)["\']?\)', re.IGNORECASE)
    
    # Known CDN domains
    CDN_DOMAINS = {
        'cdn.jsdelivr.net',
        'cdnjs.cloudflare.com',
        'unpkg.com',
        'cdn.bootcdn.net',
        'ajax.googleapis.com',
        'fonts.googleapis.com',
        'fonts.gstatic.com',
    }
    
    def __init__(self, base_domain: str, include_cdn: bool = False):
        self.base_domain = base_domain
        self.include_cdn = include_cdn
    
    def extract(self, css_content: str, css_url: str) -> List[str]:
        """Extract asset URLs from CSS content (fonts, background images)."""
        assets = set()
        css_domain = urlparse(css_url).netloc
        
        for match in self.URL_PATTERN.finditer(css_content):
            url = match.group(1).strip()
            
            # Skip data URIs and empty URLs
            if not url or url.startswith('data:'):
                continue
            
            # Resolve relative URLs based on CSS file location
            absolute_url = urljoin(css_url, url)
            
            # Check domain
            parsed = urlparse(absolute_url)
            domain = parsed.netloc
            
            # Include if same domain as base, same domain as CSS file, or CDN (if enabled)
            is_same_domain = domain == self.base_domain or domain == css_domain or domain == ''
            is_cdn = self.include_cdn and domain in self.CDN_DOMAINS
            
            if is_same_domain or is_cdn:
                assets.add(absolute_url)
        
        return list(assets)


class AssetExtractor:
    """Extracts static asset URLs (CSS, JS, images) from HTML."""
    
    # Asset extensions we want to download
    ASSET_EXTENSIONS = {
        '.css', '.js',
        '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.webp',
        '.woff', '.woff2', '.ttf', '.eot',
    }
    
    # Video extensions (optional)
    VIDEO_EXTENSIONS = {
        '.mp4', '.webm', '.ogg', '.mov', '.avi', '.mkv', '.m4v',
    }
    
    # Common CDN domains to download from
    CDN_DOMAINS = {
        'cdn.jsdelivr.net',
        'cdnjs.cloudflare.com',
        'unpkg.com',
        'cdn.bootcdn.net',
        'ajax.googleapis.com',
        'fonts.googleapis.com',
        'fonts.gstatic.com',
    }
    
    def __init__(self, base_domain: str, include_videos: bool = False, include_cdn: bool = False):
        self.base_domain = base_domain
        self.include_videos = include_videos
        self.include_cdn = include_cdn
        self.allowed_extensions = self.ASSET_EXTENSIONS.copy()
        if include_videos:
            self.allowed_extensions |= self.VIDEO_EXTENSIONS
    
    def extract(self, html: str, base_url: str) -> List[str]:
        """Extract asset URLs from HTML content."""
        soup = BeautifulSoup(html, 'lxml')
        assets = set()
        
        # CSS files - <link rel="stylesheet" href="...">
        for tag in soup.find_all('link', rel='stylesheet'):
            href = tag.get('href', '').strip()
            if href:
                assets.add(urljoin(base_url, href))
        
        # JavaScript files - <script src="...">
        for tag in soup.find_all('script', src=True):
            src = tag['src'].strip()
            if src:
                assets.add(urljoin(base_url, src))
        
        # Images - <img src="...">
        for tag in soup.find_all('img', src=True):
            src = tag['src'].strip()
            if src:
                assets.add(urljoin(base_url, src))
        
        # Favicon and other icons
        for tag in soup.find_all('link', rel=lambda x: x and 'icon' in x.lower() if x else False):
            href = tag.get('href', '').strip()
            if href:
                assets.add(urljoin(base_url, href))
        
        # Videos - <video src="..."> and <source src="...">
        if self.include_videos:
            for tag in soup.find_all('video', src=True):
                src = tag['src'].strip()
                if src:
                    assets.add(urljoin(base_url, src))
            for tag in soup.find_all('source', src=True):
                src = tag['src'].strip()
                if src:
                    assets.add(urljoin(base_url, src))
        
        # Filter to only include same-domain assets (and optionally CDN assets)
        filtered = []
        for url in assets:
            parsed = urlparse(url)
            domain = parsed.netloc
            
            # Check if domain is allowed
            is_same_domain = domain == self.base_domain or domain == ''
            is_cdn_domain = self.include_cdn and domain in self.CDN_DOMAINS
            
            if is_same_domain or is_cdn_domain:
                # Check it's an asset we care about
                path_lower = parsed.path.lower()
                if any(path_lower.endswith(ext) for ext in self.allowed_extensions):
                    filtered.append(url)
        
        return filtered


class LinkExtractor:
    """Extracts links from HTML content."""
    
    def __init__(self, url_filter: URLFilter):
        self.url_filter = url_filter
    
    def extract(self, html: str, base_url: str) -> List[str]:
        """Extract valid links from HTML content."""
        soup = BeautifulSoup(html, 'lxml')
        links = set()
        
        # Find all anchor tags
        for tag in soup.find_all('a', href=True):
            href = tag['href'].strip()
            
            if not href:
                continue
            
            # Resolve relative URLs
            absolute_url = urljoin(base_url, href)
            
            # Normalize
            normalized = self.url_filter.normalize(absolute_url)
            
            # Filter
            if self.url_filter.is_valid(normalized):
                links.add(normalized)
        
        return list(links)


class ContentProcessor:
    """Processes HTML content for local storage - rewrites URLs to local paths.
    
    Uses regex-based replacement to preserve non-standard HTML attributes 
    like Alpine.js @click directives that BeautifulSoup would corrupt.
    """
    
    # Known CDN domains
    CDN_DOMAINS = {
        'cdn.jsdelivr.net',
        'cdnjs.cloudflare.com',
        'unpkg.com',
        'cdn.bootcdn.net',
        'ajax.googleapis.com',
        'fonts.googleapis.com',
        'fonts.gstatic.com',
    }
    
    def __init__(self, base_url: str, storage: PageStorage):
        self.base_url = base_url
        parsed = urlparse(base_url)
        self.base_domain = parsed.netloc
        self.base_scheme = parsed.scheme
        self.storage = storage
    
    def process(self, html: str, page_url: str, downloaded_assets: Set[str]) -> str:
        """Process HTML for local viewing by rewriting asset URLs to local paths.
        
        Uses regex to preserve Alpine.js @ attributes that BeautifulSoup would destroy.
        """
        # Calculate relative path from page to docs root
        page_filepath = self.storage.url_to_filepath(page_url)
        docs_root = self.storage.output_dir
        try:
            rel_to_root = Path(page_filepath.parent).relative_to(docs_root)
            depth = len(rel_to_root.parts)
            prefix = '../' * depth if depth > 0 else './'
        except ValueError:
            prefix = './'
        
        def rewrite_url(url: str) -> Optional[str]:
            """Rewrite a URL to local path if it was downloaded. Returns None if not rewritten."""
            if not url:
                return None
            
            absolute_url = urljoin(page_url, url)
            
            # Check domain
            parsed = urlparse(absolute_url)
            is_same_domain = parsed.netloc == self.base_domain
            is_cdn = parsed.netloc in self.CDN_DOMAINS
            
            # Only rewrite same-domain or CDN URLs
            if not is_same_domain and not is_cdn:
                return None
            
            # Check if this asset was downloaded
            normalized = absolute_url.split('?')[0]
            if normalized not in downloaded_assets and absolute_url not in downloaded_assets:
                # For same-domain HTML pages, still rewrite even if not in assets
                if is_same_domain and not any(absolute_url.lower().endswith(ext) for ext in ['.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.webp', '.woff', '.woff2', '.ttf', '.eot']):
                    pass  # Continue to rewrite
                else:
                    return None
            
            # Convert to local path
            local_filepath = self.storage.url_to_filepath(absolute_url)
            try:
                local_rel = local_filepath.relative_to(docs_root)
                return prefix + str(local_rel)
            except ValueError:
                return None
        
        def replace_attr(match):
            """Replace URL in an HTML attribute."""
            attr_name = match.group(1)
            quote = match.group(2)
            url = match.group(3)
            
            # Skip non-URL attributes, fragments, javascript:, mailto:
            if url.startswith('#') or url.startswith('javascript:') or url.startswith('mailto:') or url.startswith('data:'):
                return match.group(0)
            
            new_url = rewrite_url(url)
            if new_url:
                return f'{attr_name}={quote}{new_url}{quote}'
            return match.group(0)
        
        # Regex patterns for URL-containing attributes
        # Match href="...", src="...", with both single and double quotes
        html = re.sub(r'(href)=(["\'])([^"\']*)\2', replace_attr, html)
        html = re.sub(r'(src)=(["\'])([^"\']*)\2', replace_attr, html)
        
        return html


class DocCrawler:
    """Main documentation crawler orchestrating all components."""
    
    def __init__(
        self,
        base_url: str,
        output_dir: str = "output",
        max_pages: int = 1000,
        rate_limit: float = 1.0,
        respect_robots: bool = True,
        user_agent: Optional[str] = None,
        download_assets: bool = True,
        include_videos: bool = False,
        include_cdn: bool = False,
    ):
        self.base_url = base_url.rstrip('/')
        self.max_pages = max_pages
        self.download_assets = download_assets
        
        # Setup paths
        self.output_path = Path(output_dir)
        self.state_file = self.output_path / '.crawler_state.json'
        
        # Initialize components
        self.state = CrawlerState(self.state_file)
        self.storage = PageStorage(self.output_path / 'docs')
        self.downloader = Downloader(
            rate_limit=rate_limit,
            respect_robots=respect_robots,
            user_agent=user_agent
        )
        self.url_filter = URLFilter(self.base_url)
        self.link_extractor = LinkExtractor(self.url_filter)
        
        parsed = urlparse(self.base_url)
        self.base_domain = parsed.netloc
        self.include_cdn = include_cdn
        self.asset_extractor = AssetExtractor(self.base_domain, include_videos=include_videos, include_cdn=include_cdn)
        self.css_asset_extractor = CSSAssetExtractor(self.base_domain, include_cdn=include_cdn)
        self.content_processor = ContentProcessor(self.base_url, self.storage)
        
        # Track downloaded assets for URL rewriting
        self.downloaded_assets: Set[str] = set()
        
        # Crawl control
        self.running = False
        self._setup_signal_handlers()
    
    def _setup_signal_handlers(self):
        """Setup graceful shutdown handlers."""
        def signal_handler(signum, frame):
            logger.info("\nReceived interrupt signal. Saving state and shutting down...")
            self.running = False
        
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
    
    def _should_continue(self) -> bool:
        """Check if crawling should continue."""
        if not self.running:
            return False
        if len(self.state.downloaded) >= self.max_pages:
            logger.info(f"Reached max pages limit ({self.max_pages})")
            return False
        return True
    
    def _download_asset(self, url: str, depth: int = 0) -> bool:
        """Download a single asset file. For CSS files, also extract and download referenced assets."""
        if url in self.downloaded_assets:
            return True
        
        # Prevent infinite recursion
        if depth > 2:
            return False
        
        try:
            # Determine if binary based on extension
            path_lower = urlparse(url).path.lower()
            is_binary = any(path_lower.endswith(ext) for ext in [
                '.png', '.jpg', '.jpeg', '.gif', '.ico', '.webp', '.svg',
                '.woff', '.woff2', '.ttf', '.eot',
                '.mp4', '.webm', '.ogg', '.mov', '.avi', '.mkv', '.m4v'
            ])
            is_css = path_lower.endswith('.css')
            
            if is_binary:
                content = self.downloader.download_binary(url)
                if content:
                    self.storage.save_binary(url, content)
                    self.downloaded_assets.add(url)
                    return True
            else:
                result = self.downloader.download(url, skip_robots=True)
                if result.success and result.content:
                    self.storage.save_page(url, result.content)
                    self.downloaded_assets.add(url)
                    
                    # If it's a CSS file, extract and download referenced assets (fonts, images)
                    if is_css:
                        css_assets = self.css_asset_extractor.extract(result.content, url)
                        for asset_url in css_assets:
                            if asset_url not in self.downloaded_assets:
                                logger.debug(f"    CSS references: {asset_url}")
                                self._download_asset(asset_url, depth + 1)
                    
                    return True
        except Exception as e:
            logger.debug(f"Failed to download asset {url}: {e}")
        
        return False
    
    def _process_page(self, result: DownloadResult) -> List[str]:
        """Process a downloaded page, download assets, and extract links."""
        if not result.is_html:
            return []
        
        # Extract and download assets first
        if self.download_assets:
            assets = self.asset_extractor.extract(result.content, result.url)
            for asset_url in assets:
                if asset_url not in self.downloaded_assets:
                    logger.debug(f"  Downloading asset: {asset_url}")
                    self._download_asset(asset_url)
        
        # Process content with URL rewriting
        processed_content = self.content_processor.process(
            result.content, 
            result.url, 
            self.downloaded_assets
        )
        
        # Save to disk
        filepath = self.storage.save_page(result.url, processed_content)
        logger.debug(f"Saved to {filepath}")
        
        # Extract links
        new_links = self.link_extractor.extract(result.content, result.url)
        
        return new_links
    
    def _rebuild_asset_cache(self):
        """Rebuild the set of downloaded assets from disk."""
        docs_dir = self.storage.output_dir
        if not docs_dir.exists():
            return
        
        asset_extensions = {'.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.webp', '.woff', '.woff2', '.ttf', '.eot'}
        
        for filepath in docs_dir.rglob('*'):
            if filepath.is_file() and filepath.suffix.lower() in asset_extensions:
                # Reconstruct the URL from the filepath
                try:
                    rel_path = filepath.relative_to(docs_dir)
                    url = f"https://{self.base_domain}/{rel_path}"
                    self.downloaded_assets.add(url)
                except ValueError:
                    pass
    
    def reprocess(self) -> dict:
        """
        Reprocess already-downloaded HTML files to download missing assets
        and rewrite URLs. Does NOT re-download HTML pages.
        
        Returns:
            dict: Reprocess statistics
        """
        self.running = True
        logger.info("Reprocessing existing HTML files to download assets...")
        
        # Rebuild asset cache from disk
        self._rebuild_asset_cache()
        initial_assets = len(self.downloaded_assets)
        logger.info(f"Found {initial_assets} existing assets on disk")
        
        # Find all HTML files
        docs_dir = self.storage.output_dir
        html_files = list(docs_dir.rglob('*.html'))
        logger.info(f"Found {len(html_files)} HTML files to reprocess")
        
        # Also find existing CSS files to extract fonts from
        css_files = list(docs_dir.rglob('*.css'))
        logger.info(f"Found {len(css_files)} CSS files to check for fonts")
        
        pages_processed = 0
        
        try:
            # First, process existing CSS files to download fonts
            for css_filepath in css_files:
                if not self.running:
                    break
                
                css_content = self.storage.read_page(css_filepath)
                if not css_content:
                    continue
                
                # Reconstruct the original URL
                try:
                    rel_path = css_filepath.relative_to(docs_dir)
                    css_url = f"https://{self.base_domain}/{rel_path}"
                except ValueError:
                    continue
                
                # Extract and download fonts/images from CSS
                css_assets = self.css_asset_extractor.extract(css_content, css_url)
                for asset_url in css_assets:
                    if asset_url not in self.downloaded_assets:
                        logger.debug(f"  CSS asset: {asset_url}")
                        self._download_asset(asset_url)
            
            # Then process HTML files
            for filepath in html_files:
                if not self.running:
                    break
                
                # Read the HTML file
                html_content = self.storage.read_page(filepath)
                if not html_content:
                    continue
                
                # Reconstruct the original URL
                try:
                    rel_path = filepath.relative_to(docs_dir)
                    page_url = f"https://{self.base_domain}/{rel_path}"
                    # Convert index.html back to directory URL
                    if str(rel_path).endswith('/index.html'):
                        page_url = f"https://{self.base_domain}/{str(rel_path)[:-10]}"
                except ValueError:
                    continue
                
                logger.info(f"[{pages_processed + 1}/{len(html_files)}] Reprocessing: {filepath.name}")
                
                # Extract and download missing assets
                if self.download_assets:
                    assets = self.asset_extractor.extract(html_content, page_url)
                    new_assets = [a for a in assets if a not in self.downloaded_assets]
                    
                    for asset_url in new_assets:
                        logger.debug(f"  Downloading asset: {asset_url}")
                        self._download_asset(asset_url)
                
                # Rewrite URLs in the HTML
                processed_content = self.content_processor.process(
                    html_content,
                    page_url,
                    self.downloaded_assets
                )
                
                # Save the updated HTML
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(processed_content)
                
                pages_processed += 1
        
        finally:
            self.downloader.close()
        
        new_assets = len(self.downloaded_assets) - initial_assets
        
        stats = {
            'pages_reprocessed': pages_processed,
            'assets_downloaded': new_assets,
            'total_assets': len(self.downloaded_assets),
        }
        
        logger.info(f"Reprocess finished. Pages: {pages_processed}, New assets: {new_assets}")
        
        return stats
    
    def crawl(self) -> dict:
        """
        Start or resume crawling.
        
        Returns:
            dict: Crawl statistics
        """
        self.running = True
        
        # Check if resuming
        if self.state.base_url and self.state.base_url != self.base_url:
            logger.warning(f"Base URL changed from {self.state.base_url} to {self.base_url}")
            logger.warning("Starting fresh crawl...")
            self.state = CrawlerState(self.state_file)
        
        # Initialize state for new crawl
        if not self.state.started_at:
            self.state.base_url = self.base_url
            self.state.started_at = datetime.now().isoformat()
            # Normalize and add seed URL
            seed_url = self.url_filter.normalize(self.base_url)
            self.state.add_to_queue([seed_url])
            self.state.save()
            logger.info(f"Starting new crawl of {self.base_url}")
        else:
            stats = self.state.get_stats()
            logger.info(f"Resuming crawl: {stats['downloaded']} downloaded, {stats['queued']} queued")
        
        # Reload downloaded assets from previous session
        if self.download_assets:
            self._rebuild_asset_cache()
        
        pages_this_session = 0
        
        try:
            while self._should_continue():
                url = self.state.get_next_url()
                
                if url is None:
                    logger.info("Queue empty - crawl complete")
                    break
                
                # Skip if already downloaded
                if self.state.is_downloaded(url):
                    continue
                
                logger.info(f"[{len(self.state.downloaded)+1}/{self.max_pages}] Downloading: {url}")
                
                # Download
                result = self.downloader.download(url)
                
                if result.success:
                    # Mark BOTH original URL and final URL (after redirects) as downloaded
                    self.state.mark_downloaded(url)
                    if result.url != url:
                        self.state.mark_downloaded(result.url)
                    
                    # Process and extract links
                    new_links = self._process_page(result)
                    self.state.add_to_queue(new_links)
                    
                    pages_this_session += 1
                    logger.debug(f"Found {len(new_links)} new links")
                else:
                    self.state.mark_failed(url)
                    logger.warning(f"Failed: {result.error}")
                
                # Save state periodically
                if pages_this_session % 10 == 0:
                    self.state.save()
        
        finally:
            # Always save state on exit
            self.state.save()
            self.downloader.close()
        
        stats = self.state.get_stats()
        stats['pages_this_session'] = pages_this_session
        stats['assets_downloaded'] = len(self.downloaded_assets)
        
        logger.info(f"Crawl finished. Pages: {stats['downloaded']}, Assets: {stats['assets_downloaded']}, Failed: {stats['failed']}, Queued: {stats['queued']}")
        
        return stats

