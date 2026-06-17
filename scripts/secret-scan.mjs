import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

const root = process.cwd();
const scanTargets = [
  "app",
  "components",
  "lib",
  "tests",
  "next.config.ts",
  "package.json",
  "README.md",
];
const ignoredDirs = new Set([
  ".git",
  ".next",
  ".npm-cache",
  ".test-dist",
  "node_modules",
]);
const riskyPatterns = [
  {
    name: "public secret environment variable",
    pattern: /NEXT_PUBLIC_(?:.*(?:SECRET|TOKEN|KEY|JWT|SERVICE_ROLE|KIS|SUPABASE_DASHBOARD))/i,
  },
  {
    name: "Supabase service role key",
    pattern: /SUPABASE_SERVICE_ROLE_KEY/i,
  },
  {
    name: "KIS credential in dashboard",
    pattern: /KIS_(?:APP|PAPER|MOCK).*_(?:KEY|SECRET)/i,
  },
  {
    name: "JWT literal",
    pattern: /eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}/,
  },
  {
    name: "long bearer token",
    pattern: /Bearer\s+[A-Za-z0-9._-]{40,}/i,
  },
];

const findings = [];

for (const target of scanTargets) {
  await scan(path.join(root, target));
}

if (findings.length > 0) {
  console.error("Dashboard secret scan failed:");
  for (const finding of findings) {
    console.error(
      `- ${finding.file}:${finding.line} ${finding.name}: ${finding.text}`,
    );
  }
  process.exitCode = 1;
}

async function scan(target) {
  let entries;
  try {
    entries = await readdir(target, { withFileTypes: true });
  } catch (error) {
    if (error?.code === "ENOTDIR") {
      await scanFile(target);
      return;
    }
    if (error?.code === "ENOENT") {
      return;
    }
    throw error;
  }

  for (const entry of entries) {
    if (entry.isDirectory() && ignoredDirs.has(entry.name)) {
      continue;
    }
    const child = path.join(target, entry.name);
    if (entry.isDirectory()) {
      await scan(child);
    } else if (isTextFile(entry.name)) {
      await scanFile(child);
    }
  }
}

async function scanFile(file) {
  const text = await readFile(file, "utf8");
  const relative = path.relative(root, file);
  text.split(/\r?\n/).forEach((line, index) => {
    if (isAllowedExample(relative, line)) {
      return;
    }
    for (const { name, pattern } of riskyPatterns) {
      if (pattern.test(line)) {
        findings.push({
          file: relative,
          line: index + 1,
          name,
          text: line.trim().slice(0, 160),
        });
      }
    }
  });
}

function isTextFile(name) {
  return /\.(?:ts|tsx|js|jsx|mjs|json|md|env\.example)$/.test(name);
}

function isAllowedExample(relative, line) {
  if (relative !== "README.md" && relative !== ".env.example") {
    return false;
  }
  return (
    line.includes("SUPABASE_DASHBOARD_JWT") ||
    line.includes("SUPABASE_ANON_KEY") ||
    line.includes("SUPABASE_SERVICE_ROLE_KEY")
  );
}
