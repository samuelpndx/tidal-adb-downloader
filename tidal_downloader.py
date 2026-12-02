#!/usr/bin/env python3
"""Automates Tidal on Android over USB debugging (ADB) to download all saved albums."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Optional

from adb_helper import AdbClient, AdbError, TIDAL_PACKAGE, UiNode, find_node

COLLECTION_LABELS = ("minha coleção", "my collection", "coleção", "collection", "biblioteca")
ALBUMS_LABELS = ("álbuns", "albums")
DOWNLOAD_LABELS = ("download", "baixar", "fazer download")
ALREADY_DOWNLOADED_LABELS = (
    "downloaded",
    "baixado",
    "remove download",
    "remover download",
    "remover dos downloads",
    "cancelar download",
    "downloading",
    "baixando",
)
IGNORED_LIST_TEXTS = {
    "albums",
    "álbuns",
    "collection",
    "coleção",
    "my collection",
    "biblioteca",
    "playlists",
    "tracks",
    "faixas",
    "artists",
    "artistas",
    "videos",
    "vídeos",
    "filter",
    "filtrar",
    "sort",
    "ordenar",
    "shuffle",
    "aleatório",
    "play",
    "tocar",
    "reproduzir",
    "home",
    "início",
    "explore",
    "explorar",
    "search",
    "buscar",
    "pesquisar",
}


def log(msg: str) -> None:
    timestamp = time.strftime("%H:%M:%S")
    print(f"[{timestamp}] {msg}", flush=True)


def load_state(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("processed_albums", []))
    except (OSError, json.JSONDecodeError):
        return set()


def save_state(path: Path, processed: set[str]) -> None:
    path.write_text(
        json.dumps({"processed_albums": sorted(processed)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def navigate_to_albums(adb: AdbClient, screen_w: int, screen_h: int) -> None:
    """Open Tidal and navigate to Collection -> Albums."""
    log("Abrindo o Tidal no Android...")
    adb.wake_screen()
    adb.launch_app(TIDAL_PACKAGE)
    time.sleep(3.5)

    nav_min_y = int(screen_h * 0.85)
    collection_node: Optional[UiNode] = None

    for attempt in range(5):
        nodes = adb.dump_ui()
        # Look only in the bottom navigation bar so we don't match buttons like
        # "Adicionar a Minha Coleção" in the Now Playing screen.
        collection_node = find_node(
            nodes,
            texts=COLLECTION_LABELS,
            exact=True,
            min_y=nav_min_y,
        )
        if collection_node is None:
            collection_node = find_node(
                nodes,
                texts=COLLECTION_LABELS,
                min_y=nav_min_y,
            )
        if collection_node is not None:
            break
        log(f"Aba Coleção não encontrada (tentativa {attempt + 1}/5), voltando...")
        adb.back()
        time.sleep(1.5)

    if collection_node is None:
        raise AdbError(
            "Não foi possível encontrar a aba 'Coleção/Collection' no Tidal. "
            "Verifique se você está logado no app e rode com --dump-ui para inspecionar a tela."
        )

    log(f"Tocando em '{collection_node.label}'...")
    adb.tap_node(collection_node)
    time.sleep(2.0)

    nodes = adb.dump_ui()
    albums_node = find_node(
        nodes,
        texts=ALBUMS_LABELS,
        exact=True,
        max_y=int(screen_h * 0.85),
    )
    if albums_node is None:
        albums_node = find_node(
            nodes,
            texts=ALBUMS_LABELS,
            max_y=int(screen_h * 0.85),
        )

    if albums_node is None:
        raise AdbError(
            "Não foi possível encontrar a seção 'Álbuns/Albums' dentro da Coleção. "
            "Rode com --dump-ui na tela da Coleção para verificar os textos exibidos."
        )

    log(f"Abrindo '{albums_node.label}'...")
    adb.tap_node(albums_node)
    time.sleep(2.5)


def extract_visible_album_candidates(
    nodes: list[UiNode],
    screen_w: int,
    screen_h: int,
) -> list[UiNode]:
    """Return one representative title node per visible album row in the list."""
    # Below the top header ("<- Álbuns") and above the floating mini-player/nav bar.
    top_y = int(screen_h * 0.10)
    bottom_y = int(screen_h * 0.78)

    def is_valid_text_node(node: UiNode) -> bool:
        if "TextView" not in node.class_name:
            return False
        text = node.text.strip()
        if not text or len(text) < 2 or text.lower() in IGNORED_LIST_TEXTS:
            return False
        x1, y1, x2, y2 = node.bounds
        cy = (y1 + y2) // 2
        if cy < top_y or cy > bottom_y:
            return False
        if x1 > int(screen_w * 0.78) or (x2 - x1) < 40:
            return False
        return True

    # Preferred path: group TextViews by their scrollable list row (list_item_id).
    grouped: dict[int, list[UiNode]] = {}
    for node in nodes:
        if node.list_item_id is not None and is_valid_text_node(node):
            grouped.setdefault(node.list_item_id, []).append(node)

    if grouped:
        rows: list[UiNode] = []
        for item_nodes in grouped.values():
            # An album row has at least Title + Artist (and usually Year).
            # Skipping 1-line items filters out headers and clipped bottom/top fragments.
            if len(item_nodes) < 2:
                continue
            item_nodes.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
            # If the title was clipped above top_y, only [Artist, Year] remain.
            if len(item_nodes) == 2 and item_nodes[1].text.isdigit() and len(item_nodes[1].text) == 4:
                continue
            rows.append(item_nodes[0])
        rows.sort(key=lambda n: (n.center[1], n.center[0]))
        return rows

    # Fallback if no scrollable container was detected in the XML hierarchy.
    min_row_gap = max(160, int(screen_h * 0.08))
    candidates = [n for n in nodes if is_valid_text_node(n)]
    candidates.sort(key=lambda n: (n.center[1], n.center[0]))
    rows = []
    for node in candidates:
        if not rows or abs(node.center[1] - rows[-1].center[1]) >= min_row_gap:
            rows.append(node)
    return rows


def trigger_album_download(
    adb: AdbClient,
    album_title: str,
    screen_h: int,
    dry_run: bool,
    delay: float,
) -> str:
    """Inspect an open album page and tap Download if not already downloaded."""
    nodes = adb.dump_ui()

    already = find_node(
        nodes,
        texts=ALREADY_DOWNLOADED_LABELS,
        max_y=int(screen_h * 0.85),
    )
    if already is not None:
        log(f"  -> '{album_title}' já está baixado ({already.label}). Pulando.")
        return "already_downloaded"

    download_node = find_node(
        nodes,
        texts=DOWNLOAD_LABELS,
        max_y=int(screen_h * 0.85),
    )
    if download_node is None:
        download_node = find_node(
            nodes,
            resource_id_contains="download",
            max_y=int(screen_h * 0.85),
        )

    if download_node is None:
        log(f"  -> Botão de download não encontrado em '{album_title}'. Pulando.")
        return "not_found"

    if download_node.checked:
        log(f"  -> '{album_title}' já marcado para download. Pulando.")
        return "already_downloaded"

    if dry_run:
        log(f"  -> [DRY-RUN] Tocaria em '{download_node.label}' para baixar '{album_title}'.")
        return "dry_run"

    log(f"  -> Iniciando download de '{album_title}'...")
    adb.tap_node(download_node)
    time.sleep(delay)
    return "downloaded"


def download_all_albums(
    adb: AdbClient,
    *,
    dry_run: bool,
    delay: float,
    max_albums: Optional[int],
    state_path: Path,
    ignore_state: bool,
) -> None:
    screen_w, screen_h = adb.get_screen_size()
    log(f"Resolução detectada: {screen_w}x{screen_h}")

    navigate_to_albums(adb, screen_w, screen_h)

    processed = set() if ignore_state else load_state(state_path)
    seen_this_run: set[str] = set()
    stats = {"downloaded": 0, "already_downloaded": 0, "not_found": 0, "dry_run": 0}
    stale_scrolls = 0

    while True:
        nodes = adb.dump_ui()
        rows = extract_visible_album_candidates(nodes, screen_w, screen_h)
        new_in_view = [r for r in rows if r.text not in seen_this_run]

        if not new_in_view:
            stale_scrolls += 1
            if stale_scrolls >= 3:
                log("Fim da lista de álbuns alcançado.")
                break
        else:
            stale_scrolls = 0

        for row in new_in_view:
            title = row.text
            seen_this_run.add(title)

            if title in processed:
                log(f"Pulando '{title}' (já registrado em {state_path.name}).")
                continue

            if max_albums is not None and len(seen_this_run) > max_albums:
                log(f"Limite de {max_albums} álbuns atingido.")
                return

            log(f"Abrindo álbum: {title}")
            adb.tap_node(row)
            time.sleep(1.8)

            result = trigger_album_download(adb, title, screen_h, dry_run, delay)
            stats[result] = stats.get(result, 0) + 1

            if not dry_run and result in ("downloaded", "already_downloaded"):
                processed.add(title)
                save_state(state_path, processed)

            adb.back()
            time.sleep(1.2)

        # Gentle scroll (~28% of screen) with slow duration to avoid fling inertia skipping albums.
        start_y = int(screen_h * 0.70)
        end_y = int(screen_h * 0.42)
        mid_x = screen_w // 2
        adb.swipe(mid_x, start_y, mid_x, end_y, duration_ms=1000)
        time.sleep(1.0)

    log(
        "Concluído! "
        f"Baixados: {stats['downloaded']}, "
        f"Já baixados: {stats['already_downloaded']}, "
        f"Não encontrados: {stats['not_found']}, "
        f"Dry-run: {stats['dry_run']}."
    )


def dump_current_ui(serial: Optional[str]) -> int:
    devices = AdbClient.list_devices()
    ready = [s for s, state in devices if state == "device"]
    if not ready:
        log("Nenhum dispositivo autorizado conectado.")
        return 1
    target = serial or ready[0]
    adb = AdbClient(serial=target)
    for node in adb.dump_ui():
        if node.text or node.content_desc or node.resource_id:
            print(
                f"text={node.text!r} desc={node.content_desc!r} "
                f"id={node.resource_id!r} class={node.class_name} "
                f"checked={node.checked} bounds={node.bounds}"
            )
    return 0


def wait_and_run(args: argparse.Namespace) -> int:
    state_path = Path(args.state_file)
    last_unauthorized_warn = 0.0
    connected_serials_handled: set[str] = set()

    log("Aguardando dispositivo Android via depuração USB (Ctrl+C para sair)...")
    while True:
        try:
            devices = AdbClient.list_devices()
        except AdbError as exc:
            log(f"Erro: {exc}")
            return 1

        # Clear handled serials once unplugged so reconnecting triggers again.
        current_ready = {
            s for s, state in devices if state == "device" and (not args.serial or s == args.serial)
        }
        connected_serials_handled &= current_ready

        unauthorized = [s for s, state in devices if state == "unauthorized"]
        if unauthorized and time.time() - last_unauthorized_warn > 10:
            log(
                f"Dispositivo {unauthorized[0]} não autorizado. "
                "Desbloqueie o celular e aceite o aviso 'Permitir depuração USB'."
            )
            last_unauthorized_warn = time.time()

        pending = sorted(current_ready - connected_serials_handled)
        if pending:
            target = pending[0]
            log(f"Dispositivo conectado: {target}")
            adb = AdbClient(serial=target)
            try:
                download_all_albums(
                    adb,
                    dry_run=args.dry_run,
                    delay=args.delay,
                    max_albums=args.max_albums,
                    state_path=state_path,
                    ignore_state=args.ignore_state,
                )
            except AdbError as exc:
                log(f"Falha na automação: {exc}")
                if args.once:
                    return 1

            connected_serials_handled.add(target)
            if args.once:
                return 0
            log("Aguardando desconexão ou próximo dispositivo USB...")

        elif args.once and not unauthorized:
            log("Nenhum dispositivo conectado. Conecte o Android com depuração USB e tente novamente.")
            return 1

        time.sleep(args.poll_interval)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Controla o Tidal no Android via ADB (USB) e baixa todos os álbuns salvos na biblioteca."
    )
    parser.add_argument("--serial", help="Serial ADB específico (opcional).")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Executa uma vez no dispositivo conectado e encerra (padrão: fica monitorando USB).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Navega pelos álbuns sem tocar no botão de download.",
    )
    parser.add_argument(
        "--dump-ui",
        action="store_true",
        help="Mostra os elementos da tela atual do Android e sai (útil para debug).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.5,
        help="Tempo de espera (segundos) após iniciar o download de cada álbum (padrão: 1.5).",
    )
    parser.add_argument(
        "--max-albums",
        type=int,
        default=None,
        help="Limita a quantidade de álbuns processados (útil para testar).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=2.0,
        help="Intervalo em segundos para verificar conexão USB (padrão: 2.0).",
    )
    parser.add_argument(
        "--state-file",
        default="tidal_state.json",
        help="Arquivo JSON para salvar álbuns já processados (padrão: tidal_state.json).",
    )
    parser.add_argument(
        "--ignore-state",
        action="store_true",
        help="Ignora o arquivo de estado e verifica todos os álbuns novamente.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.dump_ui:
            return dump_current_ui(args.serial)
        return wait_and_run(args)
    except KeyboardInterrupt:
        log("Interrompido pelo usuário.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
