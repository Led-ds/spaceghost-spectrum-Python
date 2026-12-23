"""Interface de linha de comando (CLI) do SpaceGhost-Spectrum."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from spaceghost_spectrum import __version__
from spaceghost_spectrum.analysis_package import validate_published_analysis_package
from spaceghost_spectrum.export import (
    export_iq_analysis_metadata,
    export_preserved_inputs,
    export_spectrum_json,
    render_iq_spectrum_png,
    render_sg001_comparison_png,
)
from spaceghost_spectrum.iq_input import DEFAULT_STREAM_CHUNK_BYTES
from spaceghost_spectrum.lifecycle import (
    EXIT_CANCELLED,
    EXIT_INPUT_OR_CONFLICT_ERROR,
    EXIT_INTEGRITY_OR_IO_ERROR,
    EXIT_PROCESSING_ERROR,
    EXIT_SUCCESS,
    AnalysisCancelledError,
    AnalysisConcurrencyError,
    CancellationToken,
    install_signal_handlers,
    reconcile_abandoned_analyses,
    recover_abandoned_staging,
)
from spaceghost_spectrum.orchestration import (
    SG001_DEFAULT_SEED,
    SG001_DETECTION_THRESHOLD_DB,
    SG001_FFT_SIZE,
    SG001_NOISE_POWER,
    SG001_TONE_AMPLITUDE,
    analyze_iq_session,
    execute_managed_scientific_analysis,
    run_sg001_suite,
)


def build_parser() -> argparse.ArgumentParser:
    """Constrói o parser de argumentos da CLI."""
    parser = argparse.ArgumentParser(
        prog="spaceghost-spectrum",
        description=(
            "SpaceGhost-Spectrum — motor científico de análise espectral I/Q do ecossistema "
            "Hydra21 (SG-001, SigMF CU8 capture/1, analysis/1 e reconciliação operacional)."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    sg001_parser = subparsers.add_parser(
        "sg001",
        help="Executa os três casos do experimento sintético SG-001 e exporta JSON e PNG.",
    )
    sg001_parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/sg001"),
        help="Diretório onde os arquivos spectrum.json, metadados, amostras e PNG serão gravados.",
    )
    sg001_parser.add_argument(
        "--seed",
        type=int,
        default=SG001_DEFAULT_SEED,
        help=f"Semente fixa do gerador pseudoaleatório (padrão: {SG001_DEFAULT_SEED}).",
    )
    sg001_parser.add_argument(
        "--tone-amplitude",
        type=float,
        default=SG001_TONE_AMPLITUDE,
        help=f"Amplitude linear do tom complexo (padrão: {SG001_TONE_AMPLITUDE}).",
    )
    sg001_parser.add_argument(
        "--noise-power",
        type=float,
        default=SG001_NOISE_POWER,
        help=f"Potência linear do ruído gaussiano complexo (padrão: {SG001_NOISE_POWER}).",
    )
    sg001_parser.add_argument(
        "--threshold-db",
        type=float,
        default=SG001_DETECTION_THRESHOLD_DB,
        help=(
            "Limiar experimental em dB acima da mediana espectral "
            f"(padrão: {SG001_DETECTION_THRESHOLD_DB})."
        ),
    )

    iq_parser = subparsers.add_parser(
        "analyze-iq",
        help="Importa e analisa uma sessão SigMF CU8 do Herculoids-Capture, exportando JSON e PNG.",
    )
    iq_parser.add_argument(
        "--session-dir",
        type=Path,
        required=True,
        help=(
            "Diretório da sessão com manifest.json, recording.sigmf-meta e recording.sigmf-data."
        ),
    )
    iq_parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Diretório onde spectrum.json, analysis_metadata.json e spectrum.png serão gravados.",
    )
    iq_parser.add_argument(
        "--fft-size",
        type=int,
        default=SG001_FFT_SIZE,
        help=f"Tamanho da FFT por bloco (padrão: {SG001_FFT_SIZE}).",
    )
    iq_parser.add_argument(
        "--num-blocks",
        type=int,
        default=None,
        help="Número de blocos consecutivos sem sobreposição (padrão: máximo completo disponível).",
    )
    iq_parser.add_argument(
        "--threshold-db",
        type=float,
        default=SG001_DETECTION_THRESHOLD_DB,
        help=(
            "Limiar experimental em dB acima da mediana espectral "
            f"(padrão: {SG001_DETECTION_THRESHOLD_DB})."
        ),
    )
    iq_parser.add_argument(
        "--chunk-bytes",
        type=int,
        default=DEFAULT_STREAM_CHUNK_BYTES,
        help=(
            "Tamanho do buffer de leitura incremental em bytes "
            f"(padrão: {DEFAULT_STREAM_CHUNK_BYTES})."
        ),
    )

    sci_parser = subparsers.add_parser(
        "analyze-scientific",
        help=(
            "Executa análise científica (psd_bilateral_exp/v1 + robust_baseline_cluster/v1) "
            "e publica pacote atômico analysis/1."
        ),
    )
    sci_parser.add_argument(
        "--session-dir",
        type=Path,
        required=True,
        help="Diretório da sessão SigMF CU8 (0.1.0-provisional ou capture/1).",
    )
    sci_parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Diretório raiz onde o subdiretório <analysis_id> será publicado atomicamente.",
    )
    sci_parser.add_argument(
        "--analysis-id",
        type=str,
        default=None,
        help="Identificador único da análise (gerado automaticamente se omitido).",
    )
    sci_parser.add_argument(
        "--fft-size",
        type=int,
        default=SG001_FFT_SIZE,
        help=f"Tamanho da FFT (padrão: {SG001_FFT_SIZE}).",
    )
    sci_parser.add_argument(
        "--overlap-samples",
        type=int,
        default=0,
        help="Sobreposição entre janelas FFT em amostras (padrão: 0).",
    )
    sci_parser.add_argument(
        "--chunk-bytes",
        type=int,
        default=DEFAULT_STREAM_CHUNK_BYTES,
        help=f"Buffer de leitura incremental em bytes (padrão: {DEFAULT_STREAM_CHUNK_BYTES}).",
    )
    sci_parser.add_argument(
        "--reprocess-of",
        type=str,
        default=None,
        help="Identificador de uma análise anterior para registrar reprocessamento rastreável.",
    )

    rec_parser = subparsers.add_parser(
        "recover-staging",
        help="Remove apenas diretórios de staging comprovadamente abandonados em --output-dir.",
    )
    rec_parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Diretório raiz onde os pacotes analysis/1 são publicados.",
    )
    rec_parser.add_argument(
        "--analysis-id",
        type=str,
        default=None,
        help="Opcional: restringe a recuperação exatamente a este analysis_id.",
    )

    reconcile_parser = subparsers.add_parser(
        "reconcile",
        help=(
            "Reconcilia conservadoramente estados operacionais não terminais abandonados "
            "(validando pacotes publicados sem remover nem sobrescrever pacotes finais)."
        ),
    )
    reconcile_parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Diretório raiz onde os pacotes analysis/1 e .ops/status residem.",
    )
    reconcile_parser.add_argument(
        "--analysis-id",
        type=str,
        default=None,
        help="Opcional: restringe a reconciliação exatamente a este analysis_id.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Ponto de entrada da CLI."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "sg001":
        results = run_sg001_suite(
            seed=args.seed,
            tone_amplitude=args.tone_amplitude,
            noise_power=args.noise_power,
            threshold_db_relative=args.threshold_db,
        )
        output_dir: Path = args.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        print("SpaceGhost-Spectrum — Experimento SG-001 (Simulação Sintética I/Q)")
        print("Aviso: validação de pipeline DSP; NÃO representa detecção real de hidrogênio.")
        print(
            f"Parâmetros: fs=16000.0 Hz | blocos=32 x 256 (sem sobreposição) | "
            f"resolução=62.5 Hz | janela=hann_periodic | seed={args.seed} | "
            f"A={args.tone_amplitude} | P_noise={args.noise_power} | "
            f"limiar=+{args.threshold_db:.1f} dB"
        )
        print("-" * 88)

        for res in results:
            case_dir = output_dir / res.spec.case_id
            json_path = export_spectrum_json(res, case_dir / "spectrum.json")
            export_preserved_inputs(res, case_dir)

            snr_txt = (
                f"{res.signal.params.time_domain_snr_db:+.2f} dB"
                if res.signal.params.time_domain_snr_db is not None
                else "N/A (sem tom)"
            )
            cand_txt = (
                f"{res.detection.candidate_offset_hz:+.1f} Hz"
                if res.detection.candidate_offset_hz is not None
                else "null (nenhum candidato)"
            )
            print(
                f"[{res.spec.case_id}] SNR_tempo={snr_txt} | "
                f"pico={res.detection.peak_offset_hz:+.1f} Hz "
                f"({res.detection.peak_power_db_relative:+.2f} dB) | "
                f"candidato={cand_txt} | json={json_path}"
            )

        png_path = render_sg001_comparison_png(results, output_dir / "sg001_comparison.png")
        print("-" * 88)
        print(f"Gráfico comparativo PNG gerado em: {png_path}")
        return 0

    if args.command == "analyze-iq":
        result = analyze_iq_session(
            args.session_dir,
            fft_size=args.fft_size,
            num_blocks=args.num_blocks,
            threshold_db_relative=args.threshold_db,
            chunk_bytes=args.chunk_bytes,
        )
        output_dir = args.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        json_path = export_spectrum_json(result, output_dir / "spectrum.json")
        meta_path = export_iq_analysis_metadata(result, output_dir / "analysis_metadata.json")
        png_path = render_iq_spectrum_png(result, output_dir / "spectrum.png")

        cand_txt = (
            f"{result.detection.candidate_offset_hz:+.1f} Hz"
            if result.detection.candidate_offset_hz is not None
            else "null (nenhum candidato)"
        )
        cf_txt = (
            f"{result.session.center_frequency_hz:.1f} Hz"
            if result.session.center_frequency_hz is not None
            else "null (desconhecida)"
        )
        print("SpaceGhost-Spectrum — Análise Incremental de Sessão I/Q CU8 (SG-002.2)")
        print(
            f"Sessão: {result.session.session_id} | contrato={result.session.contract_version} | "
            f"segmentos={len(result.session.segments)} | "
            f"source_kind={result.session.source_kind} | "
            f"origem={result.session.provenance_origin} | fs={result.session.sample_rate_hz:.1f} Hz"
            f" | fc={cf_txt}"
        )
        print(
            f"DSP: blocos={result.dsp_params.num_blocks} x {result.dsp_params.fft_size} "
            f"(resolução={result.spectrum.frequency_resolution_hz:.2f} Hz, "
            f"cauda descartada={result.samples_discarded_tail} amostras, "
            f"chunk={result.chunk_bytes} bytes)"
        )
        print(
            f"Integridade SHA-256 verificada: {result.session.sha256}\n"
            f"Pico: {result.detection.peak_offset_hz:+.1f} Hz "
            f"({result.detection.peak_power_db_relative:+.2f} dB) | Candidato: {cand_txt}"
        )
        print(f"Saídas: json={json_path} | metadata={meta_path} | png={png_path}")
        return 0

    if args.command == "analyze-scientific":
        token = CancellationToken()
        with install_signal_handlers(token):
            try:
                sci_res, pkg, tracker = execute_managed_scientific_analysis(
                    args.session_dir,
                    args.output_dir,
                    analysis_id=args.analysis_id,
                    reprocess_of=args.reprocess_of,
                    fft_size=args.fft_size,
                    overlap_samples=args.overlap_samples,
                    chunk_bytes=args.chunk_bytes,
                    cancellation_token=token,
                )
            except AnalysisCancelledError as exc:
                print(f"[CANCELLED] Análise cancelada cooperativamente: {exc}", file=sys.stderr)
                return EXIT_CANCELLED
            except (FileExistsError, FileNotFoundError, AnalysisConcurrencyError) as exc:
                print(f"[INPUT/CONFLICT] {exc}", file=sys.stderr)
                return EXIT_INPUT_OR_CONFLICT_ERROR
            except (ValueError, OSError) as exc:
                print(f"[INTEGRITY/IO] {exc}", file=sys.stderr)
                return EXIT_INTEGRITY_OR_IO_ERROR
            except Exception as exc:
                print(f"[PROCESSING_ERROR] {exc}", file=sys.stderr)
                return EXIT_PROCESSING_ERROR

        print("SpaceGhost-Spectrum — Pacote Científico analysis/1 (SG-004.2)")
        print(
            f"Análise: {pkg.analysis_id} | sessão={sci_res.session_id} | "
            f"estado_operacional={tracker.state.value} | "
            f"resultado_científico={sci_res.detection.scientific_outcome.value} | "
            f"candidatos={len(sci_res.detection.candidates)}"
        )
        if tracker.parent_analysis_id is not None:
            print(f"Reprocessamento rastreável de: {tracker.parent_analysis_id}")
        print(
            f"Pacote publicado atomicamente em: {pkg.package_dir}\n"
            f"  manifest={pkg.manifest_path.name} | spectrum={pkg.spectrum_csv_path.name} | "
            f"quality={pkg.quality_json_path.name} | candidates={pkg.candidates_json_path.name}\n"
            f"  status_operacional={tracker.status_path}"
        )
        return EXIT_SUCCESS

    if args.command == "recover-staging":
        report = recover_abandoned_staging(args.output_dir, target_analysis_id=args.analysis_id)
        print(
            f"Recuperação de staging em {args.output_dir}: "
            f"removidos={len(report.removed_abandoned)} | "
            f"ativos_preservados={len(report.skipped_active)} | "
            f"propriedade_nao_comprovada={len(report.skipped_unproven_ownership)} | "
            f"outras_analises={len(report.skipped_other_analysis)}"
        )
        return EXIT_SUCCESS

    if args.command == "reconcile":
        rec_report = reconcile_abandoned_analyses(
            args.output_dir,
            lambda pkg_dir, aid: validate_published_analysis_package(
                pkg_dir, expected_analysis_id=aid
            ),
            target_analysis_id=args.analysis_id,
        )
        print(
            f"Reconciliação conservadora em {args.output_dir}: "
            f"reconciliadas_completed={len(rec_report.reconciled_completed)} | "
            f"reconciliadas_failed={len(rec_report.reconciled_failed)} | "
            f"ativas_preservadas={len(rec_report.skipped_active)} | "
            f"ja_terminais={len(rec_report.skipped_already_terminal)} | "
            f"stagings_abandonados_removidos={len(rec_report.removed_abandoned_staging)}"
        )
        return EXIT_SUCCESS

    parser.error(f"Comando desconhecido: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
