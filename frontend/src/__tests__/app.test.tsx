import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ModelsResponse, Review } from "../api/types";
import { ModelPicker } from "../components/ModelPicker";
import { ReviewView } from "../components/TaskPanels";
import { StatusBadge, formatCost, formatTokens, timeAgo } from "../components/ui";
import { parseSSE } from "../hooks/useEventStream";

describe("parseSSE", () => {
  it("splits complete messages and keeps the remainder", () => {
    const chunk = 'event: task_event\ndata: {"id":1}\n\nevent: end\ndata: {}\n\nevent: task_ev';
    const { messages, rest } = parseSSE(chunk);
    expect(messages).toEqual([
      { event: "task_event", data: '{"id":1}' },
      { event: "end", data: "{}" },
    ]);
    expect(rest).toBe("event: task_ev");
  });

  it("ignores comments and keep-alive pings", () => {
    const { messages } = parseSSE(": ping\n\n");
    expect(messages).toEqual([]);
  });
});

describe("formatters", () => {
  it("formats tokens, cost and relative time", () => {
    expect(formatTokens(950)).toBe("950");
    expect(formatTokens(12_345)).toBe("12.3k");
    expect(formatTokens(2_500_000)).toBe("2.50M");
    expect(formatCost(0)).toBe("$0");
    expect(formatCost(0.0042)).toBe("$0.0042");
    expect(formatCost(1.5)).toBe("$1.50");
    const now = Date.parse("2026-01-01T00:10:00Z");
    expect(timeAgo("2026-01-01T00:09:30Z", now)).toBe("30s ago");
    expect(timeAgo("2026-01-01T00:00:00Z", now)).toBe("10m ago");
  });
});

describe("StatusBadge", () => {
  it("shows readable labels", () => {
    render(<StatusBadge status="awaiting_pr_approval" />);
    expect(screen.getByTestId("status-badge")).toHaveTextContent("PR approval");
  });
});

const models: ModelsResponse = {
  default_model: "ollama-qwen-coder",
  allow_user_override: true,
  can_override: true,
  models: [
    { key: "ollama-qwen-coder", provider: "ollama", model: "qwen", display_name: "Qwen local", local: true, available: true },
    { key: "openai-luna", provider: "openai", model: "gpt", display_name: "GPT cloud", local: false, available: false },
  ],
  agents: {
    planner: { model: "ollama-qwen-coder", fallback_models: [] },
    developer: { model: "ollama-qwen-coder", fallback_models: [] },
    debugger: { model: "ollama-qwen-coder", fallback_models: [] },
    reviewer: { model: "ollama-qwen-coder", fallback_models: [] },
  },
};

describe("ModelPicker", () => {
  it("groups local and cloud models and disables unavailable ones", () => {
    const onChange = vi.fn();
    render(<ModelPicker models={models} value={{ agents: {} }} onChange={onChange} />);
    const select = screen.getByLabelText("Model for all agents");
    const cloud = screen.getAllByRole("option", { name: /GPT cloud/ })[0];
    expect(cloud).toBeDisabled();
    fireEvent.change(select, { target: { value: "ollama-qwen-coder" } });
    expect(onChange).toHaveBeenCalledWith({ agents: {}, default_model: "ollama-qwen-coder" });
  });

  it("sets a per-agent override", () => {
    const onChange = vi.fn();
    render(<ModelPicker models={models} value={{ agents: {} }} onChange={onChange} />);
    fireEvent.change(screen.getByLabelText("Model for reviewer"), { target: { value: "ollama-qwen-coder" } });
    expect(onChange).toHaveBeenCalledWith({ agents: { reviewer: "ollama-qwen-coder" } });
  });

  it("explains when overrides are not allowed", () => {
    render(<ModelPicker models={{ ...models, can_override: false }} value={{}} onChange={() => undefined} />);
    expect(screen.getByText(/set by the administrator/)).toBeInTheDocument();
  });
});

describe("ReviewView", () => {
  const review: Review = {
    approved: false,
    summary: "Hardcoded secret found.",
    score: 4,
    tools_run: ["bandit", "ruff", "secret-scan"],
    issues: [
      { severity: "high", message: "Hardcoded secret", file: "app/config.py", line: 3, source: "secret-scan" },
      { severity: "low", message: "Long line", file: "app/x.py", line: null, source: "ruff" },
    ],
    blocking_issues: [
      { severity: "high", message: "Hardcoded secret", file: "app/config.py", line: 3, source: "secret-scan" },
    ],
  };

  it("filters to blocking issues", () => {
    render(<ReviewView review={review} />);
    expect(screen.getByText("1 blocking issue(s)")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(3);
    fireEvent.click(screen.getByLabelText("Only blocking issues"));
    expect(screen.getAllByRole("row")).toHaveLength(2);
    expect(screen.getByText("app/config.py:3")).toBeInTheDocument();
  });
});
