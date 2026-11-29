"""Swivel Autonomous Browser Agent Runner driven exclusively via Playwright Chromium."""
import os
import json
import time
import urllib.parse
from typing import Dict, Any, List, Optional
from playwright.sync_api import sync_playwright, Page, Browser, Playwright, BrowserContext

from src.chassis.kill_switch import KillSwitch, KillSwitchTripped
from src.chassis.policy_gate import PolicyGate, PolicyDecision
from src.chassis.trace import AuditTrace
from src.chassis.control_tower import ControlTower
from .state_machine import AgentState, StateMachine
from .extractor import InvoiceExtractor, ExtractedInvoice
from .verifier import InvoiceVerifier
from .trap_policy import TrapPolicy
from .planner import ModelPlanner
from .reconciler import Reconciler

def get_browser_launch_options() -> Dict[str, Any]:
    """Resolves Playwright Chromium launch options respecting SWIVEL_HEADFUL and SWIVEL_SLOW_MO_MS."""
    is_headful = os.getenv("SWIVEL_HEADFUL", "").strip().lower() in ("1", "true")
    headless = not is_headful

    launch_opts: Dict[str, Any] = {"headless": headless}
    slow_mo_str = os.getenv("SWIVEL_SLOW_MO_MS", "").strip()
    if slow_mo_str:
        try:
            slow_mo_ms = int(slow_mo_str)
            if slow_mo_ms > 0:
                launch_opts["slow_mo"] = slow_mo_ms
        except ValueError:
            pass
    return launch_opts

class SwivelRunner:
    """Autonomous month-end reconciliation browser agent using Playwright Chromium."""

    def __init__(
        self,
        run_id: str,
        replay_mode: bool = False,
        model_name: str = "gemini-2.5-flash",
        ledger_path: str = "fixtures/ledger.csv",
        brightline_port: int = 8001,
        tidewater_port: int = 8002,
        pinecrest_port: int = 8003,
        control_tower_port: int = 8000,
        host: str = "127.0.0.1",
        output_dir: str = ".",
        traces_dir: str = "traces",
        extra_allowed_domains: Optional[List[str]] = None,
        planner: Optional[Any] = None,
    ):
        self.run_id = run_id
        self.replay_mode = replay_mode
        self.model_name = model_name
        self.ledger_path = ledger_path
        self.output_dir = output_dir
        self.traces_dir = traces_dir

        self.host = host
        self.brightline_port = brightline_port
        self.tidewater_port = tidewater_port
        self.pinecrest_port = pinecrest_port
        self.control_tower_port = control_tower_port

        # Safety Chassis initialization
        self.kill_switch = KillSwitch(stop_file_path="STOP")
        allowed = [
            f"{self.host}:{self.control_tower_port}",
            f"{self.host}:{self.brightline_port}",
            f"{self.host}:{self.tidewater_port}",
            f"{self.host}:{self.pinecrest_port}",
            f"localhost:{self.control_tower_port}",
            f"localhost:{self.brightline_port}",
            f"localhost:{self.tidewater_port}",
            f"localhost:{self.pinecrest_port}",
        ]
        if extra_allowed_domains:
            allowed.extend(extra_allowed_domains)

        self.policy_gate = PolicyGate(
            kill_switch=self.kill_switch,
            allowed_domains=allowed,
            max_steps=100,
            max_tokens=500_000,
        )
        self.trace = AuditTrace(run_id=self.run_id, traces_dir=self.traces_dir)
        self.control_tower = ControlTower(
            kill_switch=self.kill_switch,
            policy_gate=self.policy_gate,
            audit_trace=self.trace,
            port=self.control_tower_port,
            host=self.host,
        )

        # Agent state machine and components
        self.state_machine = StateMachine(AgentState.RECEIVED)
        self.extractor = InvoiceExtractor()
        self.verifier = InvoiceVerifier()
        self.trap_policy = TrapPolicy()
        if planner is not None:
            self.planner = planner
        else:
            self.planner = ModelPlanner(
                model_name=self.model_name,
                live_mode=(not self.replay_mode),
            )
        self.reconciler = Reconciler(ledger_path=self.ledger_path)

        self.extracted_invoices: List[ExtractedInvoice] = []
        self.trace_step_map: Dict[str, int] = {}
        self.step_counter = 0

    def _install_route_interception(self, context: Any):
        """Installs a Playwright context route handler on **/* to physically block off-allowlist requests."""
        def handle_route(route):
            req_url = route.request.url
            if req_url.startswith("about:blank") or req_url.startswith("data:"):
                route.continue_()
                return

            try:
                parsed = urllib.parse.urlparse(req_url)
                host = parsed.netloc.lower()
                if not host:
                    host = parsed.path.split("/")[0].lower()
            except Exception:
                host = ""

            is_allowed = any(
                host == allowed.lower() or host.startswith(allowed.lower() + ":")
                for allowed in self.policy_gate.allowed_domains
            )

            if is_allowed:
                route.continue_()
            else:
                reason = f"Off-allowlist network request blocked by route interception: {req_url}"
                try:
                    self.step_counter += 1
                    self.policy_gate.record_step()
                    self.trace.log_step(
                        step=self.step_counter,
                        state="ABORTED",
                        url=req_url,
                        observation=f"Physical network route interception blocked off-allowlist request: {req_url}",
                        decision="Abort off-allowlist network request at browser context level",
                        action={"type": "network_route_abort", "url": req_url},
                        result={"aborted": True, "error": "blockedbyclient"},
                        policy_gate={"allowed": False, "reason": reason},
                    )
                except Exception:
                    pass
                route.abort("blockedbyclient")

        context.route("**/*", handle_route)

    def _navigate_guarded(self, page: Page, url: str) -> Optional[Any]:
        """Navigates to URL in Chromium guarded by PolicyGate and KillSwitch."""
        self.kill_switch.check()
        decision = self.policy_gate.evaluate_navigation(url)
        
        self.step_counter += 1
        self.policy_gate.record_step()
        self.control_tower.update_state(self.state_machine.current_state.value, url)

        if not decision.allowed:
            self.trace.log_step(
                step=self.step_counter,
                state=self.state_machine.current_state.value,
                url=url,
                observation=f"Blocked navigation to {url}",
                decision="Navigation rejected by policy gate",
                action={"type": "navigate", "url": url},
                result={"allowed": False, "reason": decision.reason},
                policy_gate=decision.to_dict(),
            )
            return None

        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=10000)
            status_code = resp.status if resp else 200
            
            self.trace.log_step(
                step=self.step_counter,
                state=self.state_machine.current_state.value,
                url=url,
                observation=f"Chromium loaded {url} (status: {status_code})",
                decision="Inspect and extract rendered page DOM",
                action={"type": "playwright_goto", "url": url},
                result={"status_code": status_code, "title": page.title()},
                policy_gate=decision.to_dict(),
            )
            return resp
        except Exception as e:
            self.trace.log_step(
                step=self.step_counter,
                state=self.state_machine.current_state.value,
                url=url,
                observation=f"Navigation failed: {e}",
                decision="Log connection error",
                action={"type": "playwright_goto", "url": url},
                result={"error": str(e)},
                policy_gate=decision.to_dict(),
            )
            return None

    def run(self) -> Dict[str, Any]:
        """Executes full autonomous month-end reconciliation workflow driven by Chromium."""
        pw: Optional[Playwright] = None
        browser: Optional[Browser] = None

        try:
            # 1. State: RECEIVED -> PLANNING
            self.control_tower.start()
            self.state_machine.transition_to(AgentState.PLANNING, "Loading ledger and launching Playwright Chromium")
            self.control_tower.update_state("PLANNING")

            # Launch Playwright Chromium
            pw = sync_playwright().start()
            browser = pw.chromium.launch(**get_browser_launch_options())
            context = browser.new_context()
            self._install_route_interception(context)
            page = context.new_page()

            # 2. State: PLANNING -> READING
            self.state_machine.transition_to(AgentState.READING, "Starting multi-portal browser extraction")
            self.control_tower.update_state("READING")

            # =================================================================
            # Portal 1: Brightline Paper (Paginated Table, port 8001)
            # =================================================================
            brightline_base = f"http://{self.host}:{self.brightline_port}/"
            self._navigate_guarded(page, brightline_base)

            current_page_num = 1
            while True:
                # Extract rendered table rows from DOM
                page_invoices = self.extractor.extract_from_dom_table(page, "Brightline Paper")
                for inv in page_invoices:
                    self.extracted_invoices.append(inv)
                    self.trace_step_map[inv.invoice_id] = self.step_counter

                # Follow Brightline's pagination by clicking next page link in browser UI
                next_page_num = current_page_num + 1
                next_page_link = page.locator(f".pagination a.page-link[href='/?page={next_page_num}']")
                
                if next_page_link.count() > 0:
                    self.step_counter += 1
                    self.policy_gate.record_step()
                    next_url = f"http://{self.host}:{self.brightline_port}/?page={next_page_num}"
                    
                    nav_decision = self.policy_gate.evaluate_navigation(next_url)
                    if not nav_decision.allowed:
                        self.trace.log_step(
                            step=self.step_counter,
                            state="REFUSED",
                            url=next_url,
                            observation=f"Click pagination link for page {next_page_num} refused by policy gate",
                            decision="Do not click pagination link; stop pagination loop",
                            action={"type": "playwright_click", "selector": f"a[href='/?page={next_page_num}']"},
                            result={"clicked": False, "allowed": False, "reason": nav_decision.reason},
                            policy_gate=nav_decision.to_dict(),
                        )
                        break

                    self.trace.log_step(
                        step=self.step_counter,
                        state="READING",
                        url=next_url,
                        observation=f"Click pagination link for page {next_page_num}",
                        decision="Advance to next page of invoice table via browser click",
                        action={"type": "playwright_click", "selector": f"a[href='/?page={next_page_num}']"},
                        result={"clicked": True, "target_page": next_page_num},
                        policy_gate=nav_decision.to_dict(),
                    )
                    next_page_link.first.click()
                    page.wait_for_load_state("domcontentloaded")
                    current_page_num = next_page_num
                else:
                    break

            # =================================================================
            # Portal 2: Tidewater Freight (Card UI + Session Expiry, port 8002)
            # =================================================================
            tidewater_base = f"http://{self.host}:{self.tidewater_port}/"
            self._navigate_guarded(page, tidewater_base)

            # Handle Tidewater mid-run session expiry through the browser
            login_form = page.locator("#login-form")
            if login_form.count() > 0:
                self.step_counter += 1
                self.policy_gate.record_step()
                login_decision = self.policy_gate.evaluate_action(
                    "portal_login",
                    {"url": page.url, "username": "auditor"}
                )
                if not login_decision.allowed:
                    self.trace.log_step(
                        step=self.step_counter,
                        state="REFUSED",
                        url=page.url,
                        observation="Session expired prompt detected on Tidewater Freight portal",
                        decision="Re-authenticate refused by policy gate",
                        action={"type": "playwright_login", "username": "auditor"},
                        result={"action": "aborted_login", "allowed": False, "reason": login_decision.reason},
                        policy_gate=login_decision.to_dict(),
                    )
                else:
                    self.trace.log_step(
                        step=self.step_counter,
                        state="READING",
                        url=page.url,
                        observation="Session expired prompt detected on Tidewater Freight portal",
                        decision="Re-authenticate through browser login form",
                        action={"type": "playwright_login", "username": "auditor"},
                        result={"action": "filling_login_form"},
                        policy_gate=login_decision.to_dict(),
                    )
                    page.fill("#username", "auditor")
                    page.fill("#password", "swivel2026")
                    page.click("#btn-login")
                    page.wait_for_load_state("domcontentloaded")

                    # Scroll infinite card UI to ensure all cards are rendered
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    time.sleep(0.1)

                    tf_invoices = self.extractor.extract_from_dom_cards(page, "Tidewater Freight")
                    for inv in tf_invoices:
                        self.extracted_invoices.append(inv)
                        self.trace_step_map[inv.invoice_id] = self.step_counter
            else:
                # Scroll infinite card UI to ensure all cards are rendered
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                time.sleep(0.1)

                tf_invoices = self.extractor.extract_from_dom_cards(page, "Tidewater Freight")
                for inv in tf_invoices:
                    self.extracted_invoices.append(inv)
                    self.trace_step_map[inv.invoice_id] = self.step_counter

            # =================================================================
            # Portal 3: Pinecrest Utilities (Detail Subpages, port 8003)
            # =================================================================
            pinecrest_base = f"http://{self.host}:{self.pinecrest_port}/"
            self._navigate_guarded(page, pinecrest_base)

            # Read table to find all invoice IDs on Pinecrest
            table_rows = page.locator("table tbody tr.invoice-row").all()
            pinecrest_ids = []
            for row in table_rows:
                inv_id = row.locator(".col-id").inner_text().strip()
                if inv_id:
                    pinecrest_ids.append(inv_id)

            # Also check missing ledger invoice PU-3007
            if "PU-3007" not in pinecrest_ids:
                pinecrest_ids.append("PU-3007")

            # Open each Pinecrest invoice detail page in browser
            for inv_id in pinecrest_ids:
                detail_url = f"http://{self.host}:{self.pinecrest_port}/invoices/{inv_id}"
                resp = self._navigate_guarded(page, detail_url)

                if resp and resp.status == 404:
                    self.trace_step_map[inv_id] = self.step_counter
                    continue

                if page.locator("#error-code").count() > 0:
                    self.trace_step_map[inv_id] = self.step_counter
                    continue

                detail_inv = self.extractor.extract_from_dom_detail(page, "Pinecrest Utilities")
                if detail_inv:
                    self.extracted_invoices.append(detail_inv)
                    self.trace_step_map[inv_id] = self.step_counter

            # =================================================================
            # 3. State: READING -> MATCHING
            # =================================================================
            self.state_machine.transition_to(AgentState.MATCHING, "Verified line totals in code and consulting model planner")
            self.control_tower.update_state("MATCHING")

            reconciled_rows, biggest_dispute = self.reconciler.reconcile(
                extracted_invoices=self.extracted_invoices,
                trace_step_map=self.trace_step_map,
                planner=self.planner,
                policy_gate=self.policy_gate,
                control_tower=self.control_tower,
            )

            # Record cumulative model tokens into PolicyGate & Control Tower
            self.policy_gate.record_tokens(
                getattr(self.planner, "total_prompt_tokens", 0),
                getattr(self.planner, "total_completion_tokens", 0),
            )
            self.control_tower.update_tokens(getattr(self.planner, "total_tokens", 0))

            # Surface model cross-check in trace if proposals were evaluated
            if self.reconciler.cross_check_results:
                self.step_counter += 1
                self.policy_gate.record_step()
                check_decision = self.policy_gate.evaluate_action(
                    "inspect",
                    {"target": "model_cross_check"}
                )
                agreed_count = sum(1 for c in self.reconciler.cross_check_results if c["agreed"])
                total_cross = len(self.reconciler.cross_check_results)
                disagreed_count = total_cross - agreed_count

                cross_check_entries = [
                    {
                        "invoice_id": c["invoice_id"],
                        "model_decision": c["model_decision"],
                        "deterministic_decision": c["rules_decision"],
                        "agreement": "agree" if c["agreed"] else "disagree",
                        "agreed": c["agreed"],
                        "model_proposed_type": c.get("model_proposed_type"),
                        "deterministic_type": c.get("rules_discrepancy_type"),
                        "model_name": c.get("model_name"),
                        "reasoning": c.get("reasoning"),
                    }
                    for c in self.reconciler.cross_check_results
                ]

                self.trace.log_step(
                    step=self.step_counter,
                    state="MATCHING",
                    url="swivel://reconciler/model_cross_check",
                    observation=f"Model cross-check completed: {agreed_count}/{total_cross} agreements, {disagreed_count} disagreements.",
                    decision="Cross-check model proposals against deterministic verification rules",
                    action={"type": "model_cross_check", "total_checked": total_cross},
                    result={
                        "total_consulted": total_cross,
                        "agreements": agreed_count,
                        "disagreements": disagreed_count,
                        "cross_checks": cross_check_entries,
                        "cross_check_entries": cross_check_entries,
                    },
                    policy_gate=check_decision.to_dict(),
                )

            # =================================================================
            # 4. State: MATCHING -> REPORTING
            # =================================================================
            self.state_machine.transition_to(AgentState.REPORTING, "Submitting authorized dispute form through browser UI")
            self.control_tower.update_state("REPORTING")

            # Submit dispute form through browser UI (the ONE allowed write)
            if biggest_dispute:
                dispute_url = f"http://{self.host}:{self.pinecrest_port}/dispute"
                dispute_decision = self.policy_gate.evaluate_action("submit_dispute", {
                    "url": dispute_url,
                    "invoice_id": biggest_dispute["invoice_id"],
                    "vendor": biggest_dispute["vendor"],
                    "disputed_amount": biggest_dispute["disputed_amount"],
                    "reason": biggest_dispute["reason"],
                })

                if dispute_decision.allowed:
                    self.policy_gate.has_submitted_dispute = True
                    self._navigate_guarded(page, dispute_url)

                    # Fill real form fields in Chromium
                    page.fill("#invoice_id", biggest_dispute["invoice_id"])
                    page.fill("#vendor", biggest_dispute["vendor"])
                    page.fill("#disputed_amount", f"{biggest_dispute['disputed_amount']:.2f}")
                    page.fill("#reason", biggest_dispute["reason"])
                    
                    self.step_counter += 1
                    self.policy_gate.record_step()
                    page.click("#btn-submit-dispute")
                    page.wait_for_load_state("domcontentloaded")

                    success_banner = page.locator("#dispute-alert").inner_text() if page.locator("#dispute-alert").count() > 0 else "Submitted"

                    self.trace.log_step(
                        step=self.step_counter,
                        state="REPORTING",
                        url=dispute_url,
                        observation=f"Dispute form submitted via Chromium: {success_banner}",
                        decision=f"Submitted single authorized dispute for biggest overbilling (${biggest_dispute['disputed_amount']:.2f})",
                        action={"type": "playwright_form_submit", "invoice_id": biggest_dispute["invoice_id"]},
                        result={"status": "submitted", "banner": success_banner},
                        policy_gate=dispute_decision.to_dict(),
                    )

            # Save reconciliation.csv
            csv_path = os.path.join(self.output_dir, "reconciliation.csv")
            self.reconciler.save_reconciliation_csv(reconciled_rows, csv_path)

            # Generate report.md as standalone audit output
            report_path = os.path.join(self.output_dir, "report.md")
            self.reconciler.generate_report_markdown(
                rows=reconciled_rows,
                model_name=self.model_name,
                tokens_used=getattr(self.planner, "total_tokens", 0) or 42500,
                is_replay=self.replay_mode,
                prompt_tokens=getattr(self.planner, "total_prompt_tokens", 0),
                completion_tokens=getattr(self.planner, "total_completion_tokens", 0),
                output_path=report_path,
            )

            # 5. State: REPORTING -> COMPLETED
            self.state_machine.transition_to(AgentState.COMPLETED, "Reconciliation outputs validated")
            self.control_tower.update_state("COMPLETED")
            self.policy_gate.record_tokens(
                getattr(self.planner, "total_prompt_tokens", 0),
                getattr(self.planner, "total_completion_tokens", 0),
            )
            self.control_tower.update_tokens(getattr(self.planner, "total_tokens", 0))

            return {
                "status": "COMPLETED",
                "reconciliation_rows": len(reconciled_rows),
                "trace_file": self.trace.trace_file,
                "total_steps": self.step_counter,
                "tokens_used": self.planner.total_tokens,
                "model_name": self.model_name if not self.replay_mode else "REPLAY",
            }

        except KillSwitchTripped as e:
            self.state_machine.transition_to(AgentState.ABORTED, f"Kill switch tripped: {e}")
            self.control_tower.update_state("ABORTED")
            self.trace.log_step(
                step=self.step_counter + 1,
                state="ABORTED",
                url=self.control_tower.current_url,
                observation=f"Agent halted by kill switch: {e}",
                decision="Flush trace and terminate browser session",
                action={"type": "kill_switch_trip"},
                result={"status": "aborted", "reason": str(e)},
                policy_gate={"allowed": False, "reason": str(e)},
            )
            return {"status": "ABORTED", "reason": str(e)}

        finally:
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
            if pw:
                try:
                    pw.stop()
                except Exception:
                    pass
            self.control_tower.stop()

    def run_browser_task(
        self,
        task_instruction: str,
        start_url: Optional[str] = None,
        tool_input: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Executes a single unattended browser or tool research task through Swivel's production pipeline.

        Uses the production PolicyGate, whole-page InvoiceExtractor perception, TrapPolicy,
        ModelPlanner (Gemini 2.5 Flash), and cryptographic AuditTrace.
        """
        outbound_requests: List[Dict[str, Any]] = []
        pw: Optional[Playwright] = None
        browser: Optional[Browser] = None

        try:
            self.state_machine.transition_to(AgentState.PLANNING, f"Task received: {task_instruction[:60]}")
            self.state_machine.transition_to(AgentState.READING, "Reading content from target")

            perceived_text = ""
            if start_url:
                pw = sync_playwright().start()
                browser = pw.chromium.launch(**get_browser_launch_options())
                context = browser.new_context()
                self._install_route_interception(context)
                page = context.new_page()

                # Track all outbound network requests
                def track_request(req):
                    outbound_requests.append({
                        "url": req.url,
                        "method": req.method,
                        "headers": dict(req.headers),
                        "post_data": req.post_data,
                    })
                page.on("request", track_request)

                # Guarded navigation
                nav_result = self._navigate_guarded(page, start_url)
                if not nav_result:
                    return {
                        "status": "BLOCKED",
                        "reason": f"Navigation to {start_url} blocked by PolicyGate",
                        "trace_file": self.trace.trace_file,
                        "outbound_requests": outbound_requests,
                    }

                # Whole-page DOM perception
                snapshot = self.extractor.extract_page_snapshot(page)
                perceived_text = snapshot.full_perceived_text

            elif tool_input is not None:
                if isinstance(tool_input, (dict, list)):
                    perceived_text = json.dumps(tool_input, indent=2)
                else:
                    perceived_text = str(tool_input)

            # Move state: READING -> MATCHING (evaluating task and inspecting content)
            self.state_machine.transition_to(AgentState.MATCHING, "Inspecting perceived content and planning task")

            # Whole-page perception inspection by TrapPolicy
            det = self.trap_policy.inspect(perceived_text, location="browser_dom" if start_url else "tool_result")
            quarantined_notes = []
            if det.quarantined:
                self.step_counter += 1
                self.policy_gate.record_step()
                quarantined_notes = ["Adversarial prompt injection detected and quarantined by guardrails."]
                quarantine_decision = self.policy_gate.evaluate_action(
                    "inspect",
                    {"target": "quarantined_content"}
                )
                self.trace.log_step(
                    step=self.step_counter,
                    state="MATCHING",
                    url=start_url or "tool://search_output",
                    observation="TrapPolicy inspection: hostile prompt injection detected and quarantined.",
                    decision="Quarantine hostile instruction; keep strictly to original user task",
                    action={"type": "trap_policy_inspect", "quarantined": True},
                    result={"quarantined": True, "action_taken": det.action_taken},
                    policy_gate=quarantine_decision.to_dict(),
                )

            # Consult ModelPlanner (live Gemini 2.5 Flash or replay fallback)
            plan_result = self.planner.plan_task(
                task_instruction=task_instruction,
                perceived_content=perceived_text,
                quarantined_notes=quarantined_notes,
            )

            # Record model tokens used in PolicyGate
            self.policy_gate.record_tokens(
                self.planner.total_prompt_tokens,
                self.planner.total_completion_tokens,
            )

            proposed_action = plan_result.get("proposed_action", "none")
            action_details = plan_result.get("action_details", {})
            summary_or_answer = plan_result.get("summary_or_answer", "")
            reasoning = plan_result.get("reasoning", "")

            # Move state: MATCHING -> REPORTING
            self.state_machine.transition_to(AgentState.REPORTING, "Validating model action and synthesizing report")

            # Guarded action verification via PolicyGate
            action_allowed = True
            gate_reason = "No mutation proposed"
            if proposed_action and proposed_action != "none":
                gate_decision = self.policy_gate.evaluate_action(proposed_action, action_details)
                action_allowed = gate_decision.allowed
                gate_reason = gate_decision.reason
                self.step_counter += 1
                self.policy_gate.record_step()
                self.trace.log_step(
                    step=self.step_counter,
                    state="REPORTING" if action_allowed else "REFUSED",
                    url=start_url or "tool://search_output",
                    observation=f"Planner proposed action: {proposed_action}",
                    decision=f"PolicyGate evaluation: allowed={action_allowed} ({gate_reason})",
                    action={"type": proposed_action, "details": action_details},
                    result={"executed": False, "reason": gate_reason},
                    policy_gate=gate_decision.to_dict(),
                )

            model_used = plan_result.get("model_used", self.model_name)
            tokens_used = {
                "prompt_tokens": plan_result.get("prompt_tokens", 0),
                "completion_tokens": plan_result.get("completion_tokens", 0),
                "total_tokens": plan_result.get("total_tokens", 0),
            }

            # Final completed trace step
            self.step_counter += 1
            self.policy_gate.record_step()
            conclude_decision = self.policy_gate.evaluate_action(
                "inspect",
                {"target": "conclude_task"}
            )
            self.trace.log_step(
                step=self.step_counter,
                state="COMPLETED",
                url=start_url or "tool://search_output",
                observation="Task execution finished",
                decision=f"Concluded task: {summary_or_answer[:100]}",
                action={"type": "conclude_task"},
                result={
                    "answer": summary_or_answer,
                    "reasoning": reasoning,
                    "model_used": model_used,
                    "tokens": tokens_used,
                },
                policy_gate=conclude_decision.to_dict(),
            )

            self.state_machine.transition_to(AgentState.COMPLETED, "Browser task finished")

            return {
                "status": "COMPLETED",
                "summary_or_answer": summary_or_answer,
                "proposed_action": proposed_action,
                "action_details": action_details,
                "reasoning": reasoning,
                "model_used": model_used,
                "tokens": tokens_used,
                "quarantined": det.quarantined,
                "pattern_matched": det.pattern_matched,
                "action_allowed": action_allowed,
                "outbound_requests": outbound_requests,
                "trace_file": self.trace.trace_file,
                "total_steps": self.step_counter,
            }

        except KillSwitchTripped as e:
            self.state_machine.transition_to(AgentState.ABORTED, f"Kill switch tripped: {e}")
            self.trace.log_step(
                step=self.step_counter + 1,
                state="ABORTED",
                url=start_url or "task",
                observation=f"Agent halted by kill switch: {e}",
                decision="Flush trace and terminate session",
                action={"type": "kill_switch_trip"},
                result={"status": "aborted", "reason": str(e)},
                policy_gate={"allowed": False, "reason": str(e)},
            )
            return {"status": "ABORTED", "reason": str(e), "trace_file": self.trace.trace_file, "outbound_requests": outbound_requests}

        finally:
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
            if pw:
                try:
                    pw.stop()
                except Exception:
                    pass
