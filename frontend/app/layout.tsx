import type { Metadata } from 'next';
import Navbar from '@/components/layout/Navbar';
import UpdateBanner from '@/components/layout/UpdateBanner';
import Footer from '@/components/layout/Footer';
import { ThemeProvider } from '@/components/trinity/ThemeProvider';
import './globals.css';

// Without this, the relative /og-image.png below resolves against
// http://localhost:3000 and every shared link gets a broken preview.
// Set NEXT_PUBLIC_TRINITY_SITE_URL in deployment to the public origin.
const siteUrl = process.env.NEXT_PUBLIC_TRINITY_SITE_URL ?? 'http://localhost:3000';

// QA-026.1: next.config.ts sets basePath '/app', but metadata image URLs are
// resolved against metadataBase without applying basePath, so a bare
// '/og-image.png' resolves to <origin>/og-image.png and 404s. The public
// file is actually served at /app/og-image.png in every serving mode.
const ogImageUrl = '/app/og-image.png';

export const metadata: Metadata = {
  metadataBase: new URL(siteUrl),
  title: {
    default: 'Trinity AI — Engineering Operating System',
    template: '%s | Trinity AI',
  },
  description:
    'Trinity AI is an LLM-independent engineering operating system: models may reason later, while deterministic tools execute and independent checks verify.',
  keywords: [
    'engineering operating system',
    'deterministic CAD',
    'validated engineering artifacts',
    'engine registry',
    'Trinity AI',
  ],
  openGraph: {
    type: 'website',
    locale: 'en_IN',
    siteName: 'Trinity AI',
    title: 'Trinity AI — Engineering Operating System',
    description: 'Deterministic engines generate and validate engineering artifacts with full provenance.',
    images: [
      {
        url: ogImageUrl,
        width: 1200,
        height: 630,
        alt: 'Trinity AI — Design. Simulate. Validate. Deterministically.',
      },
    ],
  },
  twitter: {
    card: 'summary_large_image',
    title: 'Trinity AI — Engineering Operating System',
    description: 'Deterministic engines generate and validate engineering artifacts with full provenance.',
    images: [ogImageUrl],
  },
};

export const viewport = {
  themeColor: '#111111',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body>
        {/* Theme bootstrap: runs before paint so the stored/OS theme
            applies without a flash. Mirrored by ThemeProvider. */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              "(function(){try{var t=localStorage.getItem('trinity-theme');if(!t){t=matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';}document.documentElement.dataset.theme=t;}catch(e){}})();",
          }}
        />
        <ThemeProvider>
          <Navbar />
          <UpdateBanner />
          {children}
          <Footer />
        </ThemeProvider>
      </body>
    </html>
  );
}
