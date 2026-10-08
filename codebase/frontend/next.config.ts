import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The dev-only "N" badge (route info, build and runtime errors). Bottom-left by default, where it
  // covers the sidebar's buttons; bottom-right only shares space with the occasional toast.
  devIndicators: { position: "bottom-right" },
};

export default nextConfig;
