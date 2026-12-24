// SPDX-FileCopyrightText: 2026 GUDUUOS INC.
// SPDX-License-Identifier: AGPL-3.0-only
// Enrollment secrets stay on this page; never use an external QR service.
(function () {
    'use strict';
    var host = document.getElementById('mfa-qr');
    if (!host) return;
    try {
        var secret = host.dataset.secret;
        var account = host.dataset.account;
        if (!/^[A-Z2-7]+$/.test(secret || '') || !account || typeof qrcode !== 'function') return;
        var uri = 'otpauth://totp/GuDuu:' + encodeURIComponent(account) + '?secret=' + encodeURIComponent(secret) + '&issuer=GuDuu&algorithm=SHA1&digits=6&period=30';
        var qr = qrcode(0, 'M');
        qr.addData(uri, 'Byte');
        qr.make();
        var count = qr.getModuleCount();
        var ns = 'http://www.w3.org/2000/svg';
        var svg = document.createElementNS(ns, 'svg');
        svg.setAttribute('viewBox', '0 0 ' + (count + 8) + ' ' + (count + 8));
        svg.setAttribute('role', 'img');
        svg.setAttribute('aria-label', host.dataset.label);
        svg.setAttribute('shape-rendering', 'crispEdges');
        var bg = document.createElementNS(ns, 'rect');
        bg.setAttribute('width', '100%');
        bg.setAttribute('height', '100%');
        bg.setAttribute('fill', '#fff');
        svg.appendChild(bg);
        var path = document.createElementNS(ns, 'path');
        var pixels = [];
        for (var y = 0; y < count; y++) {
            for (var x = 0; x < count; x++) {
                if (qr.isDark(y, x)) pixels.push('M' + (x + 4) + ' ' + (y + 4) + 'h1v1h-1z');
            }
        }
        path.setAttribute('d', pixels.join(''));
        path.setAttribute('fill', '#000');
        svg.appendChild(path);
        host.replaceChildren(svg);
        document.getElementById('mfa-qr-fallback').hidden = true;
    } catch (_) {
        // Manual enrollment remains available, without logging the secret.
    }
}());
