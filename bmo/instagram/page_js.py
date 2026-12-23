"""JavaScript that BMO runs inside Instagram's page, for buttons that have no reliable name."""

# Click away every banner and popup it can see.
CLOSE_POPUPS = """
() => {
    const dismissTexts = ['not now', 'cancel', 'close', 'skip', 'later', 'no thanks'];
    const buttons = Array.from(document.querySelectorAll('button, [role="button"], span, a'));
    buttons.forEach(btn => {
        const txt = btn.textContent.trim().toLowerCase();
        if (dismissTexts.includes(txt)) {
            if (btn.offsetParent !== null) btn.click();
        }
    });

    const svgs = Array.from(document.querySelectorAll('svg'));
    svgs.forEach(svg => {
        const label = (svg.getAttribute('aria-label') || '').toLowerCase();
        if (label.includes('close') || label.includes('dismiss') || label.includes('cancel')) {
            const btn = svg.closest('button') || svg.closest('[role="button"]') || svg;
            if (btn && btn.offsetParent !== null) btn.click();
        }
    });
}
"""

# Every file input on the page, and whether it looks like the story one.
FILE_INPUTS = """
() => {
    const inputs = Array.from(document.querySelectorAll("input[type='file']"));
    return inputs.map((input, idx) => {
        const rect = input.getBoundingClientRect();
        let textContext = '';
        let parent = input.parentElement;
        for (let i = 0; i < 8; i++) {
            if (!parent) break;
            textContext += ' ' + parent.textContent + ' ' + (parent.getAttribute('aria-label') || '') + ' ' + (parent.className || '');
            parent = parent.parentElement;
        }
        textContext = textContext.toLowerCase();

        let type = 'unknown';
        if (textContext.includes('story') || textContext.includes('your story')) {
            type = 'story';
        } else if (textContext.includes('post') || textContext.includes('feed') || textContext.includes('create') || textContext.includes('new')) {
            type = 'post';
        }

        return {
            index: idx,
            type: type,
            top: rect.top,
            left: rect.left,
            isVisible: rect.width > 0 || rect.height > 0 || input.offsetParent !== null
        };
    });
}
"""

# Did the screen for a new story open?
COMPOSER_IS_OPEN = """
() => {
    const elements = Array.from(document.querySelectorAll('button, div, span, [role="button"]'));
    return elements.some(el => {
        const txt = el.textContent.trim().toLowerCase();
        return txt.includes('next') || txt.includes('story') || txt.includes('share') || txt.includes('your story');
    });
}
"""

# Click the '+' icon. Returns whether there was one.
CLICK_PLUS = """
() => {
    const svg = document.querySelector('svg[aria-label="New post"]') ||
                document.querySelector('svg[aria-label="New Post"]') ||
                document.querySelector('svg[aria-label="Create"]');
    if (svg) {
        const btn = svg.closest('button') || svg.closest('[role="button"]') || svg;
        btn.click();
        return true;
    }
    return false;
}
"""

# The '+' without a name: the middle button of the bar at the bottom.
CLICK_MIDDLE_OF_BOTTOM_BAR = """
() => {
    const navs = Array.from(document.querySelectorAll('div, nav, footer'));
    for (let el of navs) {
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        if (style.position === 'fixed' && rect.bottom >= window.innerHeight - 5 && rect.width > 250) {
            const items = Array.from(el.querySelectorAll('a, button, [role="link"], [role="button"]'));
            const uniqueItems = [];
            const seenX = new Set();
            items.forEach(item => {
                const r = item.getBoundingClientRect();
                const centerX = Math.round(r.left + r.width / 2);
                if (r.width > 0 && r.height > 0 && !seenX.has(centerX)) {
                    seenX.add(centerX);
                    uniqueItems.push({ el: item, x: centerX });
                }
            });
            uniqueItems.sort((a, b) => a.x - b.x);
            if (uniqueItems.length >= 3) {
                const targetIdx = Math.floor(uniqueItems.length / 2);
                uniqueItems[targetIdx].el.click();
                return "Clicked item " + targetIdx + " out of " + uniqueItems.length + " in bottom bar";
            }
        }
    }
    return null;
}
"""

# Find what looks most like the share button (never at the top, where other people's stories are) and tap it.
CLICK_SHARE = """
() => {
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;

    // Find all potential interactive elements
    const elements = Array.from(document.querySelectorAll('div, button, span, [role="button"], a, svg, path'));
    const candidates = [];

    elements.forEach(el => {
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return;

        const txt = el.textContent.trim().toLowerCase();
        const label = (el.getAttribute('aria-label') || '').toLowerCase();

        let titleText = '';
        const title = el.querySelector('title');
        if (title) titleText = title.textContent.toLowerCase();

        const centerX = rect.left + rect.width / 2;
        const centerY = rect.top + rect.height / 2;

        let score = 0;
        const allText = (txt + ' ' + label + ' ' + titleText).trim();
        const matchesText = allText.includes('share') || allText.includes('story') || allText.includes('next') || allText.includes('your');

        if (matchesText) {
            // Score based on exact text matches
            if (allText.includes('share a story') || allText.includes('share to story')) {
                score += 500;
            } else if (allText.includes('your story')) {
                score += 450;
            } else if (allText.includes('share')) {
                score += 400;
            } else if (allText.includes('next')) {
                score += 300;
            } else if (allText.includes('story')) {
                score += 200;
            }
        }

        // Massive bonus if inside a dialog/modal container (e.g. share confirmation overlay)
        const isInsideDialog = el.closest('[role="dialog"]') || el.closest('div[class*="dialog"]') || el.closest('div[class*="modal"]');
        if (isInsideDialog) {
            score += 1000;
        }

        // Middle bottom region criteria (only enforced if NOT inside a modal/dialog)
        const isNearHorizontalCenter = Math.abs(centerX - viewportWidth / 2) < (viewportWidth * 0.25);
        const isNearBottom = rect.bottom >= viewportHeight * 0.6;

        // Crucial safety check: The element must NEVER be at the top of the viewport
        // (this avoids misidentifying the stories tray or headers at the top)
        const isNotAtTop = rect.top >= 220 && centerY >= viewportHeight * 0.4;

        if (isNotAtTop && (isInsideDialog || (isNearHorizontalCenter && isNearBottom))) {
            if (el.tagName.toLowerCase() === 'button' || el.getAttribute('role') === 'button') {
                score += 100;
            } else if (el.tagName.toLowerCase() === 'svg' || el.tagName.toLowerCase() === 'path') {
                score += 50;
            } else {
                score += 10;
            }

            // Distance penalties (only applied to non-dialog elements)
            if (!isInsideDialog) {
                const distFromCenterX = Math.abs(centerX - viewportWidth / 2);
                score -= distFromCenterX / 5;
            }

            candidates.push({ el, score });
        }
    });

    if (candidates.length > 0) {
        candidates.sort((a, b) => b.score - a.score);
        const bestCandidate = candidates[0].el;
        const clickTarget = bestCandidate.closest('button') || bestCandidate.closest('[role="button"]') || bestCandidate.closest('div[class*="html-div"]') || bestCandidate;

        // Mobile event dispatcher
        try { clickTarget.focus(); } catch(e){}

        // Trigger mousedown, mouseup, click
        const mouseEvents = ['mousedown', 'mouseup', 'click'];
        mouseEvents.forEach(evtType => {
            const evt = new MouseEvent(evtType, {
                bubbles: true,
                cancelable: true,
                view: window
            });
            clickTarget.dispatchEvent(evt);
        });

        // Trigger touchstart, touchend
        try {
            const touchStart = new TouchEvent('touchstart', { bubbles: true, cancelable: true });
            clickTarget.dispatchEvent(touchStart);
            const touchEnd = new TouchEvent('touchend', { bubbles: true, cancelable: true });
            clickTarget.dispatchEvent(touchEnd);
        } catch(e){}

        return "Clicked candidate via mobile events: " + clickTarget.tagName + " (" + clickTarget.textContent.trim() + ") with score " + candidates[0].score;
    }

    // 2. Simple text-based fallback
    for (let el of elements) {
        const txt = el.textContent.trim().toLowerCase();
        const rect = el.getBoundingClientRect();
        if (rect.top < 220 || rect.height === 0 || rect.width === 0) {
            continue;
        }
        if (txt === 'share' || txt === 'next' || txt === 'your story' || txt === 'share to story' || txt.includes('share a story')) {
            const clickTarget = el.closest('button') || el.closest('[role="button"]') || el;
            clickTarget.click();
            return "Simple text fallback clicked: " + txt;
        }
    }
    return null;
}
"""

# Click whatever says 'Log in'.
CLICK_LOG_IN = """
() => {
    const btn = document.querySelector('button[type="submit"]') ||
                document.querySelector('[type="submit"]') ||
                Array.from(document.querySelectorAll('button, div, span, [role="button"]')).find(el => {
                    const txt = el.textContent.trim().toLowerCase();
                    return txt === 'log in' || txt === 'login';
                });
    if (btn) {
        btn.click();
        return btn.tagName + " (" + btn.textContent.trim() + ")";
    }
    return null;
}
"""
