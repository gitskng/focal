from __future__ import annotations

import csv
import gzip
import html
import io
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .db import (
    LCM_STATUSES,
    RNASEQ_STATUSES,
    RNASEQ_TYPES,
    _clean_opt_float,
    _clean_opt_int,
    connect,
    get_lcm_matrix,
    get_paths,
    get_project_rnaseq_summary,
    get_rnaseq_view,
    list_projects,
    now_iso,
    upsert_lcm_block,
    upsert_lcm_target,
)

SKIP_PROJECT_DIRS = {
    "research_hub",
    "focal",
    "lab_pa",
}

SKIP_WALK_DIRS = {
    "restricted",
    ".git",
    ".venv",
    "venv",
    "env",
    "environment",
    "site-packages",
    "rlib",
    "vendor",
    "node_modules",
    "outs",
    "full_text",
    "full_texts",
    "sources",
    "source_audit",
    "geo_soft",
    "cache",
    "__pycache__",
    ".claude",
    ".local-ai",
    ".research-env",
    "czi",
    "consensus",
}

SKIP_HTML_PATTERNS = re.compile(
    r"^(index|00index|web_summary|tables|c123|main|prospective|external|skeleton)\.html$"
    r"|^body_\d"
    r"|(_body|_template|report_source|_public_files|_download_index|_directory|_repository_page|all_figures|single_figure|ipython_inline_figure)\.html$",
    re.IGNORECASE,
)

VERSIONED_HTML_RE = re.compile(r"^(.+?)_v\d+(?:_[^/]+)?\.html$", re.IGNORECASE)
SURGICAL_BLOCK_RE = re.compile(r"^[A-Z]{1,4}\d{2}-\d{3,}$")
LEGACY_NP_SUFFIX_RE = re.compile(r"^\d+NP$", re.IGNORECASE)
DUPLICATE_CPB_BLOCK_RE = re.compile(r"^CPB\d+-\d+$", re.IGNORECASE)
EXTERNAL_ACC_RE = re.compile(
    r"(?<![A-Za-z0-9])("
    r"GSE\d{4,7}|PRJNA\d{4,9}|OMIX\d{4,8}|HRA\d{5,8}|"
    r"TCGA-(?:SARC|HNSC|CESC|STAD|ESCA|DLBC|LUAD|LUSC|SKCM|ACC|BLCA|BRCA)|"
    r"CPTAC-HNSCC|CGCI-HTMCP-CC"
    r")(?![A-Za-z0-9])"
)

EXTERNAL_COHORT_CATALOG: dict[str, tuple[str, str, str]] = {
    # Allograft_Rejection
    "GSE36059": (
        "Sellares et al., Am J Transplant 2013 / Reeve et al., Am J Transplant 2013 (PMID 23356949)",
        "411 kidney transplant biopsies (35 TCMR, 65 ABMR, 281 non-rejection controls, 30 mixed/other)",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE129166": (
        "Van Loon et al., EBioMedicine 2019 (PMID 31378695)",
        "212 kidney allograft profiles across biopsy & blood (biopsy arm: 13 borderline/TCMR, 15 ABMR, 60 non-rejection controls)",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE147089": (
        "Callemeyn et al., J Am Soc Nephrol 2020 (PMID 32641395)",
        "224 kidney transplant biopsies (56 ABMR-histology biopsies, 168 non-rejection controls)",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE72925": (
        "Sigdel et al., PLoS One 2016 (PMID 27140517)",
        "168 kidney transplant biopsies (26 acute rejection/TCMR, 73 stable controls, 69 PVAN/other)",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE131179": (
        "Mueller et al., Kidney Int Rep 2019 (PMID 31292297)",
        "34 kidney allograft biopsies (16 acute TCMR, 18 normal controls; merged with GSE232825 as Cornell RNA-Seq)",
        "Bulk RNA-Seq",
    ),
    "GSE232825": (
        "Shah et al., Transplantation 2024 (PMID 38040290)",
        "57 kidney allograft biopsies (chronic active ABMR, TCMR, and normal controls; shares 28 baseline libraries with GSE131179)",
        "Bulk RNA-Seq",
    ),
    "GSE142667": (
        "Verma et al., JCI Insight 2020 (PMID 32102984)",
        "57 urinary-cell pellets from kidney transplant recipients (22 acute rejection, 35 non-rejection controls)",
        "Bulk RNA-Seq",
    ),
    "GSE277334": (
        "Madill-Thomsen & Halloran et al., Am J Transplant 2025 — INTERLIVER study (PMID 39780312)",
        "763 liver transplant biopsies (125 rejection-archetype cases, 415 non-rejection controls, 223 steatohepatitis/injury)",
        "Microarray (Affymetrix PrimeView)",
    ),
    "GSE26625": (
        "Bohne et al., J Clin Invest 2012 (PMID 22156196)",
        "110 liver transplant biopsies from weaning & post-transplant recipients (27 acute cellular rejection, 61 tolerant/stable controls, 22 paired follow-up)",
        "Microarray (Illumina HumanHT-12)",
    ),
    "GSE26622": (
        "Bohne et al., J Clin Invest 2012 (PMID 22156196)",
        "24 liver transplant biopsies comparing operationally tolerant vs non-tolerant recipients",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE13440": (
        "Asaoka et al., Liver Transpl 2009 (PMID 19938108)",
        "22 HCV+ liver transplant biopsies (9 acute cellular rejection, 13 recurrent-HCV controls; 3,834-gene array)",
        "Microarray",
    ),
    "GSE175397": (
        "Chruscinski et al., Am J Transplant 2022 (PMID 35020854)",
        "17 liver allograft biopsies comparing operationally tolerant vs non-tolerant recipients",
        "Bulk RNA-Seq",
    ),
    "GSE243887": (
        "Srivastava et al., Liver Transpl 2024 (PMID 38698335)",
        "32 pre-implantation donor liver biopsies comparing accepted vs declined donor organs",
        "Bulk RNA-Seq",
    ),
    "GSE22707": (
        "Lozano et al., Am J Transplant 2011 (PMID 21827613)",
        "72 peripheral blood PBMC samples comparing operationally tolerant liver and kidney recipients",
        "Microarray",
    ),
    # Inverted_Papilloma
    "PRJNA507589": (
        "Bell et al., Cancer 2021",
        "23 sinonasal specimens (4 normal sinonasal mucosa controls, 7 inverted papillomas [IP], 12 IP-associated SCCs [SCC-IP])",
        "Bulk RNA-Seq",
    ),
    # Liposarcoma
    "TCGA-SARC": (
        "The Cancer Genome Atlas Research Network, Cell 2017 (PMID 29100075)",
        "206 adult soft-tissue sarcomas (50 dedifferentiated liposarcomas [DDLPS] vs 156 non-liposarcoma soft-tissue sarcomas)",
        "Bulk RNA-Seq",
    ),
    "GSE159659": (
        "Percio et al., Clin Cancer Res 2021 (PMID 33648535)",
        "45 patient-matched retroperitoneal specimens from 15 donors (15 normal fat, 15 WDLPS, 15 DDLPS)",
        "Microarray (Affymetrix Clariom S)",
    ),
    "GSE244163": (
        "Crago & Singer et al., MSKCC 2023",
        "183 surgical specimens across 182 clusters (28 normal fat, 71 WDLPS, 84 DDLPS)",
        "Microarray (Affymetrix HG-U133A 2.0)",
    ),
    "GSE184199": (
        "Yang et al., Front Oncol 2021 (PMID 34631521)",
        "8 patient-matched liposarcoma specimens from 4 donors (4 WDLPS and 4 DDLPS)",
        "Bulk RNA-Seq",
    ),
    "GSE300935": (
        "Shafer & Angeles et al., 2025 (PMID 40928975)",
        "24 surgical patient specimens (8 normal fat, 8 WDLPS, 8 DDLPS)",
        "Bulk RNA-Seq",
    ),
    "GSE202361": (
        "Roland & Keung et al., Nat Cancer 2024 (PMID 38351182)",
        "64 retroperitoneal DDLPS and undifferentiated pleomorphic sarcoma biopsies on neoadjuvant checkpoint blockade",
        "Bulk RNA-Seq",
    ),
    "GSE213300": (
        "Bevill & Bernstein et al., Cancer Discov 2023",
        "35 specimens across 21 patients (10 normal adipose tissues, 16 WDLPS, 9 DDLPS)",
        "Bulk RNA-Seq",
    ),
    "GSE221492": (
        "Gruel et al., Nat Commun 2024",
        "53 liposarcoma tumor transcriptomes (LPSscore v2 reference cohort)",
        "Bulk RNA-Seq",
    ),
    "PRJNA1053633": (
        "Wang X et al., Cancer Cell Int 2024",
        "46 liposarcoma and adipocytic tumor transcriptomes (LPSscore v2 reference cohort)",
        "Bulk RNA-Seq",
    ),
    "PRJNA751390": (
        "NCBI BioProject PRJNA751390 / SRP330779",
        "11 surgical specimens (8 WDLPS tumors and 3 normal fat controls)",
        "Bulk RNA-Seq",
    ),
    "GSE320212": (
        "Evan et al., 2026 (PMID 41325133)",
        "23 advanced WDLPS/DDLPS tumor biopsies under CDK4/6 + PD-1 blockade (biopsy-level pseudobulk)",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
    "GSE322609": (
        "Christofk & Kadera et al., 2026",
        "6 paired tumor blocks from 3 patients (3 WDLPS components and 3 DDLPS components)",
        "Single-Nucleus RNA-Seq",
    ),
    "GSE324208": (
        "Ryan & Zhao et al., 2026",
        "21 primary liposarcoma tissue blocks (14 WDLPS and 7 DDLPS)",
        "Single-Cell Multiome (10x RNA + ATAC)",
    ),
    # Nasal_Polyp & Single_Cell_Studies
    "HRA000772": (
        "Wang W et al., Nat Immunol 2022 (PMID 35995950)",
        "21 sinonasal biopsies / 125,728 cells (5 healthy controls, 5 CRSsNP, 5 non-eosinophilic CRSwNP, 6 eosinophilic CRSwNP)",
        "Single-Cell RNA-Seq (10x Genomics 3' v3)",
    ),
    "GSE235711": (
        "Liao B et al., 2025",
        "18 sinonasal samples / 65,045 cells across control, CRSsNP, and CRSwNP ethmoid mucosa + 4 matched polyp–ethmoid pairs",
        "Single-Cell RNA-Seq (10x Genomics 3' v3)",
    ),
    "GSE235714": (
        "Liao B et al., 2025",
        "40 FFPE spatial ROIs from 10 donors (6 CRSwNP patients and 4 controls; 20 PanCK+ epithelial and 20 CD45+ immune regions)",
        "Spatial Transcriptomics (NanoString GeoMx DSP)",
    ),
    "GSE202100": (
        "Kotas ME et al., JCI Insight 2022",
        "9 nasal epithelial brushings / 116,358 cells (5 CRSwNP polyp brushings and 4 control ethmoid brushings)",
        "Single-Cell RNA-Seq (10x Genomics 3' v3)",
    ),
    "GSE276503": (
        "Xie Y et al., 2025",
        "29 sinonasal tissue libraries / 128,287 cells (control inferior turbinate; CRSwNP inferior turbinate, middle turbinate, and polyp)",
        "Single-Cell RNA-Seq (DNBelab C4)",
    ),
    "GSE267331": (
        "Gayvert K et al., J Allergy Clin Immunol 2024 — SINUS-52 trial",
        "155 nasal brushings from the randomized placebo-controlled dupilumab (anti-IL-4Rα) Phase 3 trial (89 baseline + 66 post-treatment)",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE210515": (
        "Pediatric Antrochoanal Polyp Paired Study (GEO GSE210515)",
        "12 paired surgical tissues from 6 children (6 antrochoanal polyps and 6 patient-matched uncinate process mucosa controls)",
        "Bulk RNA-Seq",
    ),
    "GSE179265": (
        "Nakayama T et al., J Allergy Clin Immunol 2022 (PMID 34678326)",
        "24 sinonasal tissue biopsies (17 CRSwNP nasal polyps and 7 healthy control nasal mucosae)",
        "Bulk RNA-Seq",
    ),
    "GSE143868": (
        "Deprez M et al., Am J Respir Crit Care Med 2020 (PMID 32066251)",
        "Healthy human airway single-cell atlas spanning nasal, ethmoid, turbinate, tracheal, and bronchial epithelium (8 core nasal epithelial classes)",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
    # Sequencing_First
    "GSE12452": (
        "Sengupta et al., Cancer Res 2006 / Dodd et al., PLoS One 2006 (PMID 17119049)",
        "41 laser-microdissected nasopharyngeal samples (31 NPC tumors and 10 normal nasopharyngeal epithelium controls)",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE53819": (
        "Bao YN et al., Int J Oncol 2014 (PMID 24763226)",
        "36 nasopharyngeal tissue biopsies (18 primary NPC tumors and 18 non-cancerous nasopharyngeal controls)",
        "Microarray (Agilent Whole Human Genome)",
    ),
    "GSE40290": (
        "Yao & Huang et al., GEO 2012",
        "33 nasopharyngeal biopsies (25 non-keratinizing NPC tumors and 8 normal nasopharynx controls)",
        "Microarray (CapitalBio GPL8380)",
    ),
    "GSE64634": (
        "Bo H & Xiong W et al., Oncotarget 2015 (PMID 26246469)",
        "16 laser-microdissected nasopharyngeal specimens (12 NPC tumors and 4 normal nasopharyngeal epithelium controls)",
        "Microarray (Affymetrix HG-U133 Plus 2.0)",
    ),
    "GSE13597": (
        "Bose S & Yap LF et al., Oncogene 2009 (PMID 19142888)",
        "28 nasopharyngeal biopsies (25 EBV+ undifferentiated NPC tumors and 3 normal nasopharynx controls)",
        "Microarray (Affymetrix HG-U133A)",
    ),
    "GSE61218": (
        "Fan C & Xiong W et al., Oncotarget 2015 (PMID 32972383)",
        "16 nasopharyngeal tissue biopsies (10 NPC primary tumors and 6 healthy normal nasopharyngeal mucosae)",
        "Microarray (Agilent / Arraystar)",
    ),
    "GSE68799": (
        "Dong & Ji et al., GEO 2015",
        "46 nasopharyngeal biopsies (42 Chinese NPC primary tumors and 4 non-NPC control tissues)",
        "Bulk RNA-Seq",
    ),
    "GSE118719": (
        "Lin & Pan et al., Int J Oncol 2018 (PMID 30477559)",
        "11 nasopharyngeal mucosal biopsies (7 NPC primary tumors and 4 normal nasopharyngeal controls)",
        "Bulk RNA-Seq",
    ),
    "GSE150430": (
        "Chen YP et al., Cell Res 2020 (PMID 32686767)",
        "16 individuals / ~48,584 cells (15 primary NPC tumors and 1 chronic nasopharyngitis control; 11 malignant-vs-TME patient pairs)",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
    "GSE150825": (
        "Gong L & Guan XY et al., Nat Commun 2021 (PMID 33750785)",
        "14 patients / 15 libraries (~66,627 cells: 11 primary NPC tumors vs 3 nasopharyngeal lymphoid hyperplasia reactive controls)",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
    # Sinonasal_Malignancies
    "GSE118386": (
        "De Cecco L et al., Oral Oncol 2019 (PMID 30846184)",
        "47 epithelial sinonasal carcinomas (21 non-keratinizing SCC, 13 SNUC, 13 SNEC)",
        "Microarray (Illumina WG-DASL)",
    ),
    "GSE118995": (
        "Classe M et al., Cell Rep 2018 (PMID 30332658)",
        "19 olfactory neuroblastoma (esthesioneuroblastoma) tumors spanning basal and neural molecular subgroups",
        "Bulk RNA-Seq",
    ),
    "GSE166612": (
        "Zunitch MJ et al., Cell Rep Med 2023 (PMID 36841178)",
        "6 human bulk samples (3 olfactory neuroblastomas + 3 normal olfactory mucosae) plus human ONB & mouse olfactory scRNA-Seq",
        "Bulk RNA-Seq & Single-Cell RNA-Seq",
    ),
    "GSE278145": (
        "You & Kang et al., 2025 (PMID 41498635)",
        "14 sinonasal tissue samples (7 sinonasal squamous cell carcinomas [SNSCC] and 7 normal nasal mucosae)",
        "Bulk RNA-Seq",
    ),
    "GSE278138": (
        "You & Kang et al., 2025 (PMID 41498635)",
        "6 sinonasal tissue samples (3 sinonasal SCC tumors and 3 normal nasal mucosae)",
        "DNA Methylation Array (Illumina EPIC)",
    ),
    "GSE277797": (
        "You & Kang et al., 2025 (PMID 41498635)",
        "4 donors / 8 libraries (2 sinonasal SCC tumors and 2 healthy nasal mucosa controls)",
        "Single-Nucleus Multiome (10x RNA + ATAC)",
    ),
    "GSE139522": (
        "Durante MA et al., Nat Neurosci 2020 (PMID 32066986)",
        "33,292 single cells from adult human olfactory and respiratory nasal mucosa",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
    "GSE342688": (
        "Parikh AS / Fang & Jiang et al., Cell Rep Med 2024 / 2026",
        "8 sinonasal and skull-base adenoid cystic carcinoma (ACC) patients (7 malignant-epithelial pseudobulks)",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
    "GSE342687": (
        "Fang & Jiang et al., 2026",
        "6 sinonasal and skull-base adenoid cystic carcinoma (ACC) tumor specimens",
        "Spatial Transcriptomics (10x Visium)",
    ),
    "OMIX004730": (
        "Yang L et al., Nat Cancer 2024 (CNCB OMIX004730)",
        "10 treatment-naive olfactory neuroblastoma (ONB) primary tumors",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
    "GSE244117": (
        "Finlay JB & Goldstein BJ et al., 2024",
        "96 spatial AOI segments across 12 olfactory neuroblastoma specimens and normal olfactory epithelium",
        "Spatial Transcriptomics (NanoString GeoMx DSP)",
    ),
    "GSE196228": (
        "Jurmeister P et al., Nat Commun 2022 (PMID 36443295)",
        "513 sinonasal and skull-base tumors across 23 diagnostic classes (97 SNUC, 90 ONB, 49 adenoCA, 46 SCC, 25 ACC, 23 melanoma, etc.)",
        "DNA Methylation Array (Illumina 450K / EPIC)",
    ),
    "GSE17433": (
        "Tripodi D et al., J Pathol 2009 (PMID 19903339)",
        "18 sinonasal samples (9 intestinal-type adenocarcinomas [ITAC] and 9 contralateral normal sinus mucosae)",
        "Microarray (Custom GPL8957)",
    ),
    "GSE52252": (
        "Wang X & Oliveira AM et al., Nat Genet 2014 (PMID 24859338)",
        "41 mesenchymal tumors including PAX3-MAML3 biphenotypic sinonasal sarcomas (BSNS) and comparator sarcomas",
        "Microarray (Illumina HumanHT-12)",
    ),
    "GSE153002": (
        "Ferrarotto R et al., Clin Cancer Res 2021",
        "37 salivary gland specimens (30 salivary adenoid cystic carcinomas and 7 normal salivary gland tissues)",
        "Microarray (Affymetrix)",
    ),
    "GSE210171": (
        "Parikh AS & Puram SV et al., Cell Rep 2022 (PMID 36450256)",
        "7 head-and-neck salivary adenoid cystic carcinoma patients (25 Smart-seq2 plates across primary, nodal, and recurrent sites)",
        "Single-Cell RNA-Seq (SMART-seq2)",
    ),
    "GSE282732": (
        "Chen & Zhao et al., 2024 (PMID 39697346)",
        "70 salivary adenoid cystic carcinoma & control samples (25 primary ACC, 34 lung metastases, 11 normal salivary glands)",
        "Bulk RNA-Seq",
    ),
    "GSE294016": (
        "Rieke DT & Zuljan E et al., 2025 (PMID 40506428)",
        "75 salivary gland carcinomas (55 adenoid cystic carcinomas plus MEC, salivary duct, and basal cell carcinomas)",
        "Bulk RNA-Seq",
    ),
    "GSE102349": (
        "Zhang L & Yao K et al., Clin Cancer Res 2017 (PMID 28851814)",
        "113 endemic nasopharyngeal carcinoma (NPC) primary tumors",
        "Bulk RNA-Seq",
    ),
    "GSE208281": (
        "De Cecco L et al., Br J Cancer 2023 (PMID 37949350)",
        "50 non-endemic nasopharyngeal carcinoma (NPC) primary tumors",
        "Bulk RNA-Seq",
    ),
    "GSE287519": (
        "Monti M & Vermi W et al., 2025 (PMID 41791790)",
        "15 untreated sinonasal mucosal melanoma patient-derived tumor cell lines",
        "Bulk RNA-Seq",
    ),
    "GSE293187": (
        "Avishai & Drier et al., 2025 (PMID 41286405)",
        "1 recurrent HPV-related multiphenotypic sinonasal carcinoma (2 CD45-depleted Smart-seq2 plate records)",
        "Single-Cell RNA-Seq (SMART-seq2)",
    ),
    "GSE298563": (
        "RPMI-2650 Sinonasal SCC Hypoxia Study (GEO GSE298563, 2025)",
        "RPMI-2650 nasal squamous cell carcinoma cell line under normoxia vs hypoxia",
        "Bulk RNA-Seq",
    ),
    "GSE336720": (
        "Chauvin & Bourdeaut et al., 2026",
        "68 rhabdoid tumor & SMARCB1-rescue/decitabine perturbation libraries (G401i and I2A models + patient compendia)",
        "Bulk RNA-Seq",
    ),
    "GSE344432": (
        "Miyamoto et al., 2026",
        "7 SMARCB1-deficient epithelioid sarcoma cell lines (14 baseline control libraries ± doxycycline SMARCB1 restoration)",
        "Bulk RNA-Seq",
    ),
    # Unknown_Primary
    "TCGA-HNSC": (
        "The Cancer Genome Atlas Network, Nature 2015 (PMID 25631445)",
        "520 head and neck squamous cell carcinomas (97 HPV-positive [73 adjudicated oropharyngeal], 417 HPV-negative, 6 unresolved)",
        "Bulk RNA-Seq",
    ),
    "TCGA-CESC": (
        "The Cancer Genome Atlas Research Network, Nature 2017 (PMID 28112728)",
        "304 cervical squamous cell carcinomas and endocervical adenocarcinomas (281 HPV-positive)",
        "Bulk RNA-Seq",
    ),
    "TCGA-STAD": (
        "The Cancer Genome Atlas Research Network, Nature 2014 (PMID 25079317)",
        "Combined with TCGA-ESCA (572 gastric and esophageal carcinomas, including EBV+ and MSI subsets) as non-HPV specificity control",
        "Bulk RNA-Seq",
    ),
    "TCGA-ESCA": (
        "The Cancer Genome Atlas Research Network, Nature 2017 (PMID 28052061)",
        "Combined with TCGA-STAD (572 esophageal and gastric carcinomas) as non-HPV mucosal specificity control",
        "Bulk RNA-Seq",
    ),
    "CPTAC-HNSCC": (
        "Huang C et al., Cancer Cell 2021 (PMID 33417831)",
        "110 HPV-negative head and neck squamous cell carcinoma patients (176 tumor libraries averaged per patient)",
        "Bulk RNA-Seq",
    ),
    "CGCI-HTMCP-CC": (
        "Gagliardi A et al., Nat Genet 2020 — NCI CGCI Ugandan Cervical Cohort (PMID 32747824)",
        "118 HPV-positive Ugandan cervical carcinomas (72 HIV-positive, 46 HIV-negative; 112 survival-evaluable)",
        "Bulk RNA-Seq",
    ),
    "GSE112026": (
        "Guo T & Califano JA et al., Clin Cancer Res 2019 — Johns Hopkins Cohort (PMID 31142503)",
        "47 primary HPV-positive oropharyngeal squamous cell carcinomas with clinical T/N staging (plus 25 normal controls)",
        "Bulk RNA-Seq",
    ),
    "GSE74927": (
        "Zhang Y & Sartor MA et al., Cancer Res 2016 — University of Michigan Cohort (PMID 27197188)",
        "36 head and neck squamous cell carcinomas (18 HPV-positive and 18 HPV-negative)",
        "Bulk RNA-Seq",
    ),
    "GSE151666": (
        "Rader JS et al., Washington University Cervical Cohort (GEO GSE151666, 2020)",
        "68 primary cervical carcinomas with FIGO staging (58 HPV-positive and 10 HPV-undetected)",
        "Bulk RNA-Seq",
    ),
    "GSE171898": (
        "WashU & Vanderbilt Dual-Center Oropharyngeal Cohort (GEO GSE171898, 2021)",
        "311 oropharyngeal squamous cell carcinomas across two centers (262 HPV-positive and 49 HPV-negative)",
        "Bulk RNA-Seq",
    ),
    "GSE183454": (
        "UT Southwestern Vulvar Squamous Carcinoma Cohort (GEO GSE183454, 2021)",
        "23 primary vulvar squamous cell carcinomas (12 HPV-positive and 11 HPV-negative by ISH/PCR)",
        "Bulk RNA-Seq",
    ),
    "GSE253560": (
        "Argentine Anal SIL & Squamous Carcinoma Cohort (GEO GSE253560, 2024)",
        "70 anal lesions (31 low-grade SIL, 16 high-grade SIL, and 23 invasive anal squamous cell carcinomas)",
        "Bulk RNA-Seq",
    ),
    "GSE233236": (
        "Yang Y et al., Pan-Cancer B-Cell Single-Cell Atlas (GEO GSE233236, 2024)",
        "13 tumor and lymphoid B-cell libraries used for single-cell B-cell state reference mapping",
        "Single-Cell RNA-Seq (10x Genomics)",
    ),
}

STATUS_ALIASES = {
    "ok": "sequenced",
    "pass": "qc_passed",
    "passed": "qc_passed",
    "qc": "qc_passed",
    "qc_passed": "qc_passed",
    "seq": "sequenced",
    "sequenced": "sequenced",
    "done": "dissected",
    "captured": "dissected",
    "dissected": "dissected",
    "have": "dissected",
    "true": "dissected",
    "1": "dissected",
    "yes": "dissected",
    "y": "dissected",
    "queue": "queued",
    "queued": "queued",
    "next": "queued",
    "redo": "redo",
    "repeat": "redo",
    "low_reads": "redo",
    "hold": "hold",
    "on_hold": "hold",
    "missing": "hold",
    "need": "need",
    "todo": "need",
    "pending": "need",
    "false": "need",
    "0": "need",
    "no": "need",
    "n": "need",
}


def _assert_not_restricted(path: Path) -> None:
    if any(part.lower() == "restricted" for part in path.parts):
        raise PermissionError(f"Refusing to access restricted path: {path}")


def _should_skip_dir(dirname: str) -> bool:
    low = dirname.lower()
    return (
        dirname.startswith(".")
        or low in SKIP_WALK_DIRS
        or low.endswith("-env")
        or low.endswith("_env")
        or low.startswith("source_audit")
        or low.startswith("run_202")
    )


def _safe_walk_files(root: Path, max_depth: int = 5) -> list[Path]:
    _assert_not_restricted(root)
    results: list[Path] = []

    def _rec(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for e in entries:
            if e.is_symlink():
                continue
            if e.is_dir():
                if not _should_skip_dir(e.name):
                    _rec(e, depth + 1)
            elif e.is_file():
                results.append(e)

    _rec(root, 1)
    return results


def _mtime_date(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return ""


def _parse_readme(project_dir: Path) -> tuple[str, str, str]:
    readme_path = project_dir / "README.md"
    _assert_not_restricted(readme_path)
    if not readme_path.is_file():
        # Check immediate subprojects (e.g. multi-pipeline directories)
        sub_texts: list[str] = []
        for sub in sorted(project_dir.iterdir(), key=lambda p: p.name.lower()):
            if sub.is_dir() and not _should_skip_dir(sub.name):
                sr = sub / "README.md"
                if sr.is_file():
                    _assert_not_restricted(sr)
                    sub_texts.append(f"## {sub.name}\n\n" + sr.read_text(encoding="utf-8", errors="replace").strip())
        full = "\n\n---\n\n".join(sub_texts)
        if not full:
            return "", "", ""
        first_para = next((ln.strip() for ln in full.splitlines() if ln.strip() and not ln.strip().startswith("#")), "")
        return "", first_para[:420], full[:24000]

    full_raw = readme_path.read_text(encoding="utf-8", errors="replace")
    lines = full_raw.splitlines()
    title = ""
    summary_lines: list[str] = []
    in_code = False
    for raw in lines:
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            if summary_lines:
                break
            continue
        if in_code or not line:
            if summary_lines and not line:
                break
            continue
        if line.startswith("# "):
            if not title:
                title = line[2:].strip()
            continue
        if line.startswith("#"):
            if summary_lines:
                break
            continue
        summary_lines.append(line)
        if len(" ".join(summary_lines)) > 360:
            break
    summary = " ".join(summary_lines)
    if len(summary) > 420:
        summary = summary[:417].rstrip() + "..."
    return title, summary, full_raw[:24000]


def _parse_changelog(changelog_path: Path, max_entries: int = 80) -> list[dict[str, Any]]:
    _assert_not_restricted(changelog_path)
    if not changelog_path.is_file():
        return []
    lines = changelog_path.read_text(encoding="utf-8", errors="replace").splitlines()
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for raw in lines:
        s = raw.strip()
        if s.startswith("## "):
            if current:
                entries.append(current)
                if len(entries) >= max_entries:
                    current = None
                    break
            heading = s[3:].strip()
            m = re.match(r"^(\d{4}-\d{2}-\d{2}(?:\s*\([^)]+\))?)\s*[-–—:]\s*(.+)$", heading)
            if m:
                current = {"date": m.group(1), "title": m.group(2).strip(), "bullets": []}
            else:
                current = {"date": "", "title": heading, "bullets": []}
        elif current is not None and s.startswith("- "):
            if len(current["bullets"]) < 8:
                bullet = s[2:].strip()
                if len(bullet) > 420:
                    bullet = bullet[:417].rstrip() + "..."
                current["bullets"].append(bullet)
    if current and len(entries) < max_entries:
        entries.append(current)
    return entries


def _extract_html_title(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(16384)
    except OSError:
        return ""
    for pat in (r"<title[^>]*>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>"):
        m = re.search(pat, head, re.IGNORECASE | re.DOTALL)
        if m:
            clean = re.sub(r"<[^>]+>", "", m.group(1))
            clean = html.unescape(" ".join(clean.split())).strip()
            if clean and len(clean) <= 140:
                return clean
    return ""


def _classify_report_category(rel_posix: str) -> str:
    low = rel_posix.lower()
    if "manuscript" in low:
        return "Manuscript"
    if "literature" in low or "review" in low:
        return "Literature Review"
    if "single_cell" in low:
        return "Single-Cell"
    return "Analysis Report"


def discover_project_reports(project_dir: Path, readme_raw: str = "") -> list[dict[str, Any]]:
    all_files = _safe_walk_files(project_dir, max_depth=5)
    html_candidates: list[Path] = []
    fallback_candidates: list[Path] = []

    for f in all_files:
        rel_parts_low = [p.lower() for p in f.relative_to(project_dir).parts]
        if "public" in rel_parts_low:
            continue
        suf = f.suffix.lower()
        try:
            sz = f.stat().st_size
        except OSError:
            continue

        if suf == ".html":
            # shortcut: skips HTML > 35 MB (raw histo dumps), raise cap if embedding giant single-file atlases
            if sz < 64 or sz > 35 * 1024 * 1024:
                continue
            if SKIP_HTML_PATTERNS.search(f.name):
                continue
            if "gene_donor_curation" in "/".join(rel_parts_low):
                continue
            html_candidates.append(f)
        elif suf in (".pdf", ".md"):
            in_report_dir = any(p in ("report", "reports") for p in rel_parts_low[:-1])
            is_notes = suf == ".md" and any(k in f.name.upper() for k in ("ADDENDUM", "REVISION_NOTES", "ANALYSIS_REPORT"))
            if (in_report_dir or is_notes) and 200 <= sz <= 25 * 1024 * 1024 and f.name.upper() != "INDEX.MD":
                fallback_candidates.append(f)

    # Filter superseded _v1.._v4 HTML drafts when unversioned base HTML exists in the same folder
    candidate_names_by_dir: dict[Path, set[str]] = {}
    for f in html_candidates:
        candidate_names_by_dir.setdefault(f.parent, set()).add(f.name.lower())

    reports: list[dict[str, Any]] = []
    for f in html_candidates:
        mv = VERSIONED_HTML_RE.match(f.name)
        if mv:
            base_html = f"{mv.group(1).lower()}.html"
            if base_html in candidate_names_by_dir.get(f.parent, set()):
                continue
        rel_posix = f.relative_to(project_dir).as_posix()
        featured = (rel_posix in readme_raw) or (f.name in readme_raw)
        title = _extract_html_title(f) or f.stem.replace("_", " ").replace("-", " ")
        reports.append(
            {
                "rel_path": rel_posix,
                "filename": f.name,
                "title": title,
                "kind": "html",
                "category": _classify_report_category(rel_posix),
                "featured": featured,
                "size_kb": max(1, f.stat().st_size // 1024),
                "updated_at": _mtime_date(f),
            }
        )

    # Include key PDF / Markdown reports when no HTML reports exist (or when explicitly featured in README)
    has_html = len(reports) > 0
    for f in fallback_candidates:
        rel_posix = f.relative_to(project_dir).as_posix()
        featured = (rel_posix in readme_raw) or (f.name in readme_raw)
        if has_html and not featured:
            continue
        kind = "pdf" if f.suffix.lower() == ".pdf" else "markdown"
        reports.append(
            {
                "rel_path": rel_posix,
                "filename": f.name,
                "title": f.stem.replace("_", " "),
                "kind": kind,
                "category": "Report (" + kind.upper() + ")",
                "featured": featured,
                "size_kb": max(1, f.stat().st_size // 1024),
                "updated_at": _mtime_date(f),
            }
        )

    reports.sort(key=lambda r: (not r["featured"], r["kind"] != "html", r["updated_at"] or "", r["rel_path"]), reverse=False)
    # Within featured / non-featured groups, sort newest updated_at first
    featured_list = sorted([r for r in reports if r["featured"]], key=lambda r: r["updated_at"], reverse=True)
    other_list = sorted([r for r in reports if not r["featured"]], key=lambda r: (r["kind"] == "html", r["updated_at"]), reverse=True)
    return featured_list + other_list


def _summarize_metadata_csv(path: Path, rel_posix: str) -> dict[str, Any] | None:
    _assert_not_restricted(path)
    low_name = path.name.lower()
    if any(
        low_name.endswith(suf)
        for suf in ("_counts.csv", "counts.csv", "_expr.csv", "_norm_matrix.csv", "_genes.csv", "cibersortx_results.csv", "_scores.csv")
    ) or low_name.startswith("ensembl_"):
        return None
    if "clinical_info" in low_name:
        # Skip raw clinical sheets in case sensitive fields sit outside restricted/
        return None

    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=delim)
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    if not headers or len(headers) > 40:
        return None

    rows: list[dict[str, str]] = []
    for r in reader:
        rows.append(r)
        if len(rows) >= 5000:
            break
    if not rows:
        return None

    # Identify safe patient / donor / de-identified block count
    donor_col = next(
        (
            h
            for h in headers
            if h.lower() in ("patient", "patient_id", "case_id", "nps_id", "patient_index", "donor", "donor_id")
        ),
        None,
    )
    block_col = next((h for h in headers if h.lower() in ("block_id", "anonymized_library_id")), None)

    unique_cases: set[str] = set()
    id_col_used = donor_col or block_col
    if id_col_used:
        for r in rows:
            val = (r.get(id_col_used) or "").strip()
            if val and val.upper() != "NA" and not SURGICAL_BLOCK_RE.match(val):
                unique_cases.add(val)

    # Summarize informative categorical breakdowns
    cat_candidates = (
        "type",
        "group",
        "grp",
        "sample_group",
        "diagnosis",
        "sample_type",
        "cell_type",
        "dissection_type",
        "roi",
        "region",
        "has_lcm",
        "has_bulk",
        "eos_level",
        "class",
        "cohort",
    )
    breakdowns: list[dict[str, Any]] = []
    header_map = {h.lower(): h for h in headers if h}
    for cand in cat_candidates:
        col = header_map.get(cand)
        if not col:
            continue
        counts: Counter[str] = Counter()
        for r in rows:
            v = (r.get(col) or "").strip()
            if not v or v.upper() == "NA" or SURGICAL_BLOCK_RE.match(v):
                continue
            counts[v] += 1
        if 1 <= len(counts) <= 12:
            breakdowns.append(
                {
                    "column": col,
                    "counts": [{"label": k, "count": c} for k, c in counts.most_common(10)],
                }
            )
        if len(breakdowns) >= 4:
            break

    # Safe display headers (hide columns containing surgical pathology accession IDs)
    safe_headers = []
    for h in headers:
        if not h:
            continue
        sample_vals = [(r.get(h) or "").strip() for r in rows[:25] if (r.get(h) or "").strip()]
        if sample_vals and any(SURGICAL_BLOCK_RE.match(v) for v in sample_vals):
            continue
        safe_headers.append(h)

    return {
        "rel_path": rel_posix,
        "name": path.name,
        "rows": len(rows),
        "unique_cases": len(unique_cases) if unique_cases else None,
        "case_unit": (id_col_used or "").replace("_", " "),
        "columns": safe_headers[:16],
        "breakdowns": breakdowns,
        "updated_at": _mtime_date(path),
    }


def _enrich_external_cohorts(
    project_dir: Path,
    ext_accessions: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    # Auto-parse any local GEO SOFT or series_matrix headers in this project for uncataloged cohorts
    local_meta: dict[str, dict[str, str]] = {}
    geo_soft_dir = project_dir / "3_reanalysis" / "input" / "geo_soft"
    if geo_soft_dir.is_dir():
        for gf in geo_soft_dir.glob("*_geo.txt"):
            acc = gf.name.split("_")[0]
            try:
                head = gf.read_text(encoding="utf-8", errors="replace")[:16384]
                title = next(iter(re.findall(r"^!Series_title = (.*)", head, re.M)), "")
                pmid = next(iter(re.findall(r"^!Series_pubmed_id = (.*)", head, re.M)), "")
                stype = next(iter(re.findall(r"^!Series_type = (.*)", head, re.M)), "")
                nsamp = len(re.findall(r"^!Series_sample_id = ", head, re.M))
                tech = "Microarray" if "array" in stype.lower() else ("RNA-Seq" if "sequencing" in stype.lower() else stype)
                local_meta[acc] = {
                    "paper": f"{title} (PMID {pmid})" if pmid else (title or f"NCBI GEO {acc}"),
                    "composition": f"{nsamp} samples" if nsamp else "",
                    "technique": tech or "Transcriptomics",
                }
            except OSError:
                pass

    for acc, item in ext_accessions.items():
        if acc in EXTERNAL_COHORT_CATALOG:
            paper, comp, tech = EXTERNAL_COHORT_CATALOG[acc]
            item["paper"] = paper
            item["composition"] = comp
            item["technique"] = tech
        elif acc in local_meta:
            lm = local_meta[acc]
            item["paper"] = lm["paper"]
            item["composition"] = lm["composition"] or (f"{item['samples']} samples" if item.get("samples") else "Public reference cohort")
            item["technique"] = lm["technique"]
        else:
            item["paper"] = f"Public reference dataset ({acc})"
            item["composition"] = f"{item['samples']} samples" if item.get("samples") else "See repository series record"
            item["technique"] = "Single-Cell" if "sc" in str(item.get("source", "")).lower() else "RNA-Seq / Microarray"
    return sorted(ext_accessions.values(), key=lambda x: x["accession"])


def analyze_project_inputs(project_dir: Path, readme_raw: str = "") -> dict[str, Any]:
    all_files = _safe_walk_files(project_dir, max_depth=5)
    tables: list[dict[str, Any]] = []
    docs: list[dict[str, str]] = []
    ext_accessions: dict[str, dict[str, Any]] = {}

    for m in EXTERNAL_ACC_RE.finditer(readme_raw):
        acc = m.group(1)
        ext_accessions.setdefault(acc, {"accession": acc, "samples": None, "source": "README"})

    for f in all_files:
        rel = f.relative_to(project_dir)
        rel_posix = rel.as_posix()
        parts_low = [p.lower() for p in rel.parts]

        # Detect external accessions from folder or file names
        for m in EXTERNAL_ACC_RE.finditer(rel_posix):
            acc = m.group(1)
            info = ext_accessions.setdefault(acc, {"accession": acc, "samples": None, "source": rel.parts[0]})
            if f.suffix.lower() == ".csv" and any(k in f.name.lower() for k in ("_meta", "_pheno", "_labels")) and f.stat().st_size <= 2_000_000:
                try:
                    n_lines = max(0, sum(1 for _ in f.open("r", encoding="utf-8", errors="replace")) - 1)
                    if n_lines > 0:
                        info["samples"] = n_lines
                except OSError:
                    pass

        # Skip results/output/literature/scripts/generated folders for primary input table cards
        if any(
            p in ("results", "output", "figures", "literature", "1_literature", "scripts", "pipeline", "slides", "reports", "standardized", "public", "per_sample")
            for p in parts_low
        ):
            continue

        if f.name.lower() in ("readme.md", "provenance.md", "design.md") and len(rel.parts) >= 2:
            if any(k in parts_low for k in ("input", "2_lpsscore", "cohort")):
                try:
                    snippet = f.read_text(encoding="utf-8", errors="replace").strip()[:2400]
                    docs.append({"rel_path": rel_posix, "content": snippet})
                except OSError:
                    pass
            continue

        if f.suffix.lower() in (".csv", ".tsv") and f.stat().st_size <= 3_000_000:
            # Skip individual GEO files from cluttering primary in-house table list
            if EXTERNAL_ACC_RE.search(f.name) or "provenance/sequencing_runs" in rel_posix.lower() or "embeddings_rna" in rel_posix.lower() or "pilot/" in rel_posix.lower() or "subtype/" in rel_posix.lower():
                continue
            if any(k in parts_low for k in ("input", "metadata", "3_histo_analysis")) or "summary" in f.name.lower():
                summary = _summarize_metadata_csv(f, rel_posix)
                if summary:
                    tables.append(summary)

    return {
        "tables": tables[:12],
        "docs": docs[:4],
        "external_cohorts": _enrich_external_cohorts(project_dir, ext_accessions),
    }


def resolve_project_report_file(project_folder: str, rel_path: str) -> Path:
    if not project_folder:
        raise KeyError("Project has no workspace folder")
    base = Path(project_folder).resolve()
    target = (base / rel_path).resolve()
    if not target.is_relative_to(base):
        raise PermissionError("Path escapes project directory")
    _assert_not_restricted(target)
    if not target.is_file():
        raise KeyError(f"Report file not found: {rel_path}")
    return target


def _infer_default_compartments(slug: str, readme_text: str) -> list[str]:
    low = f"{slug} {readme_text}".lower()
    if "gland" in low or "polyp" in low or "papilloma" in low:
        return ["EPITHELIAL", "STROMA", "GLAND", "IMMUNE"]
    return ["TUMOR", "STROMA", "EPITHELIAL", "IMMUNE"]


def _compute_last_updated(entry: Path, changelog: list[dict[str, Any]], reports: list[dict[str, Any]]) -> str:
    candidates: list[str] = []
    for c in changelog:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", c.get("date") or "")
        if m:
            candidates.append(m.group(1))
    for p in (entry / "CHANGELOG.md", entry / "README.md"):
        if p.is_file():
            d = _mtime_date(p)
            if d:
                candidates.append(d)
    for r in reports:
        if r.get("updated_at"):
            candidates.append(r["updated_at"])
    return max(candidates) if candidates else _mtime_date(entry)


def sync_workspace_projects() -> list[dict[str, Any]]:
    projects_dir = get_paths()["projects_dir"]
    if not projects_dir.is_dir():
        return list_projects(include_archived=True)

    ts = now_iso()
    with connect() as conn:
        for entry in sorted(projects_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            name = entry.name
            low = name.lower()
            if name.startswith(".") or low in SKIP_PROJECT_DIRS or low.startswith("code_review"):
                continue
            if low == "restricted":
                continue

            readme_title, readme_summary, readme_full = _parse_readme(entry)
            changelog = _parse_changelog(entry / "CHANGELOG.md")
            reports = discover_project_reports(entry, readme_full)
            inputs_info = analyze_project_inputs(entry, readme_full)
            last_updated = _compute_last_updated(entry, changelog, reports)

            display_name = name.replace("_", " ")
            if readme_title and " - " in readme_title:
                subtitle = readme_title.split(" - ", 1)[1].strip()
                if subtitle and not readme_summary.startswith(subtitle):
                    readme_summary = f"{subtitle}. {readme_summary}".strip()

            existing = conn.execute("SELECT slug FROM projects WHERE slug = ?", (name,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE projects
                    SET folder_path = ?, readme_summary = ?, readme_full = ?,
                        last_updated = ?, changelog_json = ?, reports_json = ?,
                        inputs_json = ?, synced_at = ?
                    WHERE slug = ?
                    """,
                    (
                        str(entry),
                        readme_summary,
                        readme_full,
                        last_updated,
                        json.dumps(changelog),
                        json.dumps(reports),
                        json.dumps(inputs_info),
                        ts,
                        name,
                    ),
                )
            else:
                comps = _infer_default_compartments(name, readme_summary)
                conn.execute(
                    """
                    INSERT INTO projects (
                        slug, name, folder_path, archived, compartments_json,
                        readme_summary, readme_full, last_updated, changelog_json,
                        reports_json, inputs_json, synced_at, updated_at
                    ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        display_name,
                        str(entry),
                        json.dumps(comps),
                        readme_summary,
                        readme_full,
                        last_updated,
                        json.dumps(changelog),
                        json.dumps(reports),
                        json.dumps(inputs_info),
                        ts,
                        ts,
                    ),
                )
    reconcile_np_clinical_blocks()
    backfill_rnaseq_alignment_metrics()
    return list_projects(include_archived=True)


def preview_csv(csv_text: str) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    headers = list(reader.fieldnames or [])
    sample_rows = []
    for idx, row in enumerate(reader):
        if idx >= 5:
            break
        sample_rows.append(row)
    return {"headers": headers, "sample_rows": sample_rows}


def _normalize_status(raw: str, fallback: str = "need") -> str:
    val = (raw or "").strip().lower()
    if not val:
        return fallback
    if val in LCM_STATUSES:
        return val
    return STATUS_ALIASES.get(val, fallback)


def _extract_compartment_from_library_id(lib_id: str) -> str:
    # Matches IDs such as LIB_0101_EPITHELIAL -> EPITHELIAL
    parts = [p for p in re.split(r"[_\-\s]+", lib_id.strip()) if p]
    if len(parts) >= 2 and re.match(r"^[A-Za-z][A-Za-z0-9]{1,20}$", parts[-1]) and not parts[-1].isdigit():
        return parts[-1].upper()
    return ""


def import_lcm_csv(
    project_slug: str,
    csv_text: str,
    mapping: dict[str, Any],
) -> dict[str, int]:
    mode = str(mapping.get("mode") or "targets").strip().lower()
    block_col = str(mapping.get("block_col") or "").strip()
    if not block_col:
        raise ValueError("block_col mapping is required")

    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    blocks_touched = 0
    targets_touched = 0
    skipped = 0

    type_filter_col = str(mapping.get("type_filter_col") or "").strip()
    type_filter_val = str(mapping.get("type_filter_val") or "").strip().lower()
    slide_col = str(mapping.get("slide_col") or "").strip()
    subgroup_cols = [c.strip() for c in (mapping.get("subgroup_cols") or []) if str(c).strip()]
    if not subgroup_cols and mapping.get("subgroup_col"):
        subgroup_cols = [str(mapping["subgroup_col"]).strip()]
    notes_col = str(mapping.get("notes_col") or "").strip()
    default_assay = str(mapping.get("default_assay") or "RNA").strip() or "RNA"

    for row in reader:
        if type_filter_col and type_filter_val:
            if str(row.get(type_filter_col) or "").strip().lower() != type_filter_val:
                skipped += 1
                continue
        bid = str(row.get(block_col) or "").strip()
        if not bid or SURGICAL_BLOCK_RE.match(bid):
            skipped += 1
            continue

        subgroup_parts = [str(row.get(c) or "").strip() for c in subgroup_cols if str(row.get(c) or "").strip()]
        subgroup = " / ".join(subgroup_parts)
        slide_id = str(row.get(slide_col) or "").strip() if slide_col else ""
        notes = str(row.get(notes_col) or "").strip() if notes_col else ""

        upsert_lcm_block(
            project_slug=project_slug,
            block_id=bid,
            slide_id=slide_id,
            subgroup=subgroup,
            default_assay=default_assay,
            notes=notes,
        )
        blocks_touched += 1

        if mode == "blocks":
            comps = [str(c).strip().upper() for c in (mapping.get("init_compartments") or []) if str(c).strip()]
            if not comps:
                continue
            has_lcm_col = str(mapping.get("has_lcm_col") or "").strip()
            have_status = _normalize_status(str(mapping.get("have_status") or "dissected"), "dissected")
            need_status = _normalize_status(str(mapping.get("need_status") or "need"), "need")
            row_status = need_status
            if has_lcm_col:
                raw_flag = str(row.get(has_lcm_col) or "").strip().lower()
                row_status = have_status if raw_flag in ("true", "1", "yes", "y", "t") else need_status
            for comp in comps:
                upsert_lcm_target(
                    project_slug=project_slug,
                    block_id=bid,
                    compartment=comp,
                    fields={"status": row_status, "assay": default_assay, "slide_id": slide_id},
                )
                targets_touched += 1
        else:
            comp_col = str(mapping.get("compartment_col") or "").strip()
            lib_col = str(mapping.get("library_col") or "").strip()
            comp = str(row.get(comp_col) or "").strip().upper() if comp_col else ""
            lib_id = str(row.get(lib_col) or "").strip() if lib_col else ""
            if not comp and lib_id:
                comp = _extract_compartment_from_library_id(lib_id)
            if not comp:
                comp = str(mapping.get("default_compartment") or "").strip().upper()
            if not comp:
                continue

            status_col = str(mapping.get("status_col") or "").strip()
            fallback_status = _normalize_status(str(mapping.get("default_status") or "need"), "need")
            st = _normalize_status(str(row.get(status_col) or ""), fallback_status) if status_col else fallback_status

            fields: dict[str, Any] = {
                "status": st,
                "assay": str(row.get(mapping.get("assay_col", "")) or default_assay).strip() or default_assay,
            }
            if slide_id:
                fields["slide_id"] = slide_id
            if lib_id:
                fields["library_id"] = lib_id
            for field_key, col_key in (
                ("cap_tube_id", "cap_col"),
                ("batch_id", "batch_col"),
                ("library_status", "library_status_col"),
                ("unit", "unit_col"),
            ):
                cname = str(mapping.get(col_key) or "").strip()
                if cname and str(row.get(cname) or "").strip():
                    fields[field_key] = str(row.get(cname)).strip()
            for num_key, col_key in (
                ("target_amount", "target_amount_col"),
                ("collected_amount", "collected_amount_col"),
                ("rin", "rin_col"),
                ("qubit", "qubit_col"),
            ):
                cname = str(mapping.get(col_key) or "").strip()
                if cname and str(row.get(cname) or "").strip():
                    try:
                        fields[num_key] = float(str(row.get(cname)).strip())
                    except ValueError:
                        pass
            if notes:
                fields["notes"] = notes

            upsert_lcm_target(project_slug=project_slug, block_id=bid, compartment=comp, fields=fields)
            targets_touched += 1

    return {"blocks_processed": blocks_touched, "targets_upserted": targets_touched, "rows_skipped": skipped}


def export_lcm_csv(
    project_slug: str | None = None,
    status_filter: str | None = None,
    batch_id: str | None = None,
    assay: str | None = None,
    search: str | None = None,
) -> str:
    matrix = get_lcm_matrix(
        project_slug=project_slug,
        status_filter=status_filter,
        batch_id=batch_id,
        assay=assay,
        search=search,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "project_slug",
            "block_id",
            "subgroup",
            "slide_id",
            "compartment",
            "status",
            "assay",
            "cap_tube_id",
            "batch_id",
            "target_amount",
            "collected_amount",
            "unit",
            "rin",
            "qubit",
            "library_id",
            "library_status",
            "dissected_at",
            "notes",
        ]
    )
    for b in matrix["blocks"]:
        tmap = b.get("targets") or {}
        if not tmap:
            writer.writerow(
                [
                    b["project_slug"],
                    b["block_id"],
                    b["subgroup"],
                    b["slide_id"],
                    "",
                    "",
                    b["default_assay"],
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    b["notes"],
                ]
            )
            continue
        for comp, t in sorted(tmap.items()):
            writer.writerow(
                [
                    b["project_slug"],
                    b["block_id"],
                    b["subgroup"],
                    t.get("slide_id") or b["slide_id"],
                    comp,
                    t["status"],
                    t["assay"],
                    t["cap_tube_id"],
                    t["batch_id"],
                    t["target_amount"] if t["target_amount"] is not None else "",
                    t["collected_amount"] if t["collected_amount"] is not None else "",
                    t["unit"],
                    t["rin"] if t["rin"] is not None else "",
                    t["qubit"] if t["qubit"] is not None else "",
                    t["library_id"],
                    t["library_status"],
                    t["dissected_at"],
                    t["notes"] or b["notes"],
                ]
            )
    return buf.getvalue()


# --- RNA-Seq Library Workbook (.xlsx / .csv) Import & Export ---

RNASEQ_PROJECT_CODE_MAP: dict[str, tuple[str, str]] = {
    "HNSCCUP": ("Unknown_Primary", "HNSCCUP"),
    "TONSIL": ("Unknown_Primary", "TONSIL"),
    "IP": ("Inverted_Papilloma", ""),
    "LPS": ("Liposarcoma", ""),
    "NP": ("Nasal_Polyp", ""),
    "NPC_1": ("Sequencing_First", ""),
    "SNUC": ("Sinonasal_Malignancies", ""),
}


def _xlsx_sheets_matrices(data: bytes) -> list[list[list[str]]]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel_ns = {"r": "http://schemas.openxmlformats.org/package/2006/relationships"}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.findall(".//m:t", ns)))

        date_styles: set[int] = set()
        if "xl/styles.xml" in names:
            stroot = ET.fromstring(zf.read("xl/styles.xml"))
            custom_fmts: dict[int, str] = {}
            nf_el = stroot.find("m:numFmts", ns)
            if nf_el is not None:
                for nf in nf_el.findall("m:numFmt", ns):
                    custom_fmts[int(nf.attrib["numFmtId"])] = nf.attrib.get("formatCode", "")
            builtin_dates = set(range(14, 23)) | set(range(45, 48))
            xfs = stroot.find("m:cellXfs", ns)
            if xfs is not None:
                for idx, xf in enumerate(xfs.findall("m:xf", ns)):
                    nfid = int(xf.attrib.get("numFmtId", "0"))
                    fcode = custom_fmts.get(nfid, "").lower()
                    fcode_clean = re.sub(r'"[^"]*"|\[[^\]]*\]', "", fcode)
                    if nfid in builtin_dates or (any(ch in fcode_clean for ch in ("y", "d")) and "m" in fcode_clean):
                        date_styles.add(idx)

        sheet_paths: list[str] = []
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rid_map: dict[str, str] = {}
            for rel in rels_root.findall("r:Relationship", rel_ns):
                tgt = rel.attrib.get("Target", "").lstrip("/")
                if not tgt.startswith("xl/"):
                    tgt = f"xl/{tgt}"
                rid_map[rel.attrib.get("Id", "")] = tgt
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            r_attr = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            for sh in wb_root.findall(".//m:sheets/m:sheet", ns):
                sp = rid_map.get(sh.attrib.get(r_attr, ""), "")
                if sp in names:
                    sheet_paths.append(sp)
        if not sheet_paths:
            sheet_paths = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))

        def _col_idx(ref: str) -> int:
            letters = "".join(ch for ch in ref if ch.isalpha()).upper()
            n = 0
            for ch in letters:
                n = n * 26 + (ord(ch) - 64)
            return n - 1

        matrices: list[list[list[str]]] = []
        for sp in sheet_paths:
            wroot = ET.fromstring(zf.read(sp))
            matrix: list[list[str]] = []
            for row_el in wroot.findall(".//m:sheetData/m:row", ns):
                vals: dict[int, str] = {}
                max_c = -1
                for c_el in row_el.findall("m:c", ns):
                    ci = _col_idx(c_el.attrib.get("r", "A1"))
                    max_c = max(max_c, ci)
                    ctype = c_el.attrib.get("t", "")
                    s_idx = int(c_el.attrib.get("s", "-1")) if "s" in c_el.attrib else -1
                    v_el = c_el.find("m:v", ns)
                    is_el = c_el.find("m:is", ns)
                    val = ""
                    if ctype == "s" and v_el is not None and v_el.text is not None:
                        val = shared[int(v_el.text)]
                    elif ctype == "inlineStr" and is_el is not None:
                        val = "".join(t.text or "" for t in is_el.findall(".//m:t", ns))
                    elif ctype == "e":
                        val = ""
                    elif v_el is not None and v_el.text is not None:
                        raw_v = v_el.text.strip()
                        if ctype in ("str", "b"):
                            val = raw_v
                        elif s_idx in date_styles:
                            try:
                                serial = float(raw_v)
                                if 20000 <= serial <= 80000:
                                    val = (date(1899, 12, 30) + timedelta(days=int(round(serial)))).isoformat()
                                else:
                                    val = raw_v
                            except ValueError:
                                val = raw_v
                        else:
                            val = raw_v
                    vals[ci] = val.strip()
                if max_c >= 0:
                    matrix.append([vals.get(i, "") for i in range(max_c + 1)])
            matrices.append(matrix)
        return matrices


def parse_xlsx_bytes(data: bytes) -> list[dict[str, str]]:
    matrices = _xlsx_sheets_matrices(data)
    matrix = matrices[0] if matrices else []
    if not matrix:
        return []
    headers = [h.strip() for h in matrix[0]]
    out: list[dict[str, str]] = []
    for r in matrix[1:]:
        if not any(r):
            continue
        out.append({headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers)) if headers[i]})
    return out


def parse_tabular_upload(data: bytes, filename: str = "") -> list[dict[str, str]]:
    if filename.lower().endswith(".xlsx") or data[:4] == b"PK\x03\x04":
        return parse_xlsx_bytes(data)
    text = data.decode("utf-8", errors="replace").lstrip("\ufeff")
    first_line = text.splitlines()[0] if text.strip() else ""
    delim = "\t" if ("\t" in first_line and "," not in first_line) else ","
    return [dict(r) for r in csv.DictReader(io.StringIO(text), delimiter=delim)]


def _discover_alignment_metrics() -> tuple[dict[str, int], dict[int, int], dict[str, int], dict[int, int], dict[str, int], dict[int, int]]:
    reads_by_sid: dict[str, int] = {}
    reads_by_stt: dict[int, int] = {}
    mapped_by_sid: dict[str, int] = {}
    mapped_by_stt: dict[int, int] = {}
    tx_by_sid: dict[str, int] = {}
    tx_by_stt: dict[int, int] = {}

    def _rec(sid: str, stt_val: int | None, tot: int | None, mp: int | None, tx: int | None) -> None:
        s = (sid or "").strip().strip('"')
        stt_n = stt_val
        if stt_n is None:
            if s.isdigit():
                stt_n = int(s)
            elif len(s) >= 6 and s[:6].isdigit():
                stt_n = int(s[:6])
        if s:
            if tot:
                reads_by_sid.setdefault(s, tot)
            if mp:
                mapped_by_sid.setdefault(s, mp)
            if tx:
                tx_by_sid.setdefault(s, tx)
        if stt_n is not None:
            if tot:
                reads_by_stt.setdefault(stt_n, tot)
            if mp:
                mapped_by_stt.setdefault(stt_n, mp)
            if tx:
                tx_by_stt.setdefault(stt_n, tx)

    projects_dir = get_paths()["projects_dir"]

    # 1. Project metadata CSVs (prefer curated per-project tables first)
    if projects_dir.is_dir():
        meta_relpaths = (
            "Nasal_Polyp/2_bioinformatics/input/metadata_draft.csv",
            "Unknown_Primary/input/discovery/metadata.csv",
            "Sinonasal_Malignancies/2_bioinformatics/input/cohort/bulk/bulk_metadata.csv",
            "Sinonasal_Malignancies/2_bioinformatics/input/cohort/lcm/lcm_metadata.csv",
            "Sequencing_First/2_bioinformatics/input/NPC_Diagnostic/metadata.csv",
            "Liposarcoma/2_lpsscore/data/NUS/blinded_metadata.csv",
            "Liposarcoma/2_lpsscore/data/NUS/bulk_lcm_metadata.csv",
            "Inverted_Papilloma/2_final_analysis/input/sample_metadata.csv",
        )
        ip_anon_to_stt: dict[str, int] = {}
        for rel in meta_relpaths:
            mf = projects_dir / rel
            if not mf.is_file():
                continue
            _assert_not_restricted(mf)
            try:
                with mf.open("r", encoding="utf-8", errors="replace") as fh:
                    for r in csv.DictReader(fh):
                        sid = (
                            r.get("library_id")
                            or r.get("sample_id")
                            or r.get("")
                            or r.get("new_id")
                            or ""
                        ).strip()
                        stt_v = _clean_opt_int(r.get("stt"))
                        tot = _clean_opt_int(r.get("depth") or r.get("sequencing_depth") or r.get("total"))
                        mp = _clean_opt_int(
                            r.get("aligned_reads")
                            or r.get("uniquely aligned")
                            or r.get("uniquely_aligned_reads")
                            or r.get("mapped_counts")
                        )
                        tx = _clean_opt_int(r.get("transcript_counts") or r.get("transcript_count"))
                        _rec(sid, stt_v, tot, mp, tx)
                        if r.get("new_id") and r.get("new_id") != sid:
                            _rec(str(r.get("new_id")), stt_v, tot, mp, tx)
                        anon = (r.get("anonymized_library_id") or "").strip()
                        if anon and sid.isdigit():
                            ip_anon_to_stt[anon] = int(sid)
            except OSError:
                pass

        # Compute detected transcript count (>0 counts) for Inverted_Papilloma from IP_LCM_gene_counts.csv
        ip_gc = projects_dir / "Inverted_Papilloma" / "2_final_analysis" / "input" / "IP_LCM_gene_counts.csv"
        if ip_gc.is_file() and ip_anon_to_stt:
            _assert_not_restricted(ip_gc)
            try:
                with ip_gc.open("r", encoding="utf-8", errors="replace") as fh:
                    rdr = csv.reader(fh)
                    hdr = [c.strip().strip('"') for c in next(rdr, [])]
                    col_stts = [(idx, ip_anon_to_stt[c]) for idx, c in enumerate(hdr) if idx > 0 and c in ip_anon_to_stt]
                    counts = {stt_n: 0 for _, stt_n in col_stts}
                    for row in rdr:
                        for idx, stt_n in col_stts:
                            if idx < len(row) and row[idx] not in ("0", "", "0.0"):
                                counts[stt_n] += 1
                    for stt_n, cnt in counts.items():
                        if cnt > 0:
                            tx_by_stt.setdefault(stt_n, cnt)
            except OSError:
                pass

    # 2. External sequencing alignment output directories (user_kv alignment_dirs / FOCAL_ALIGNMENT_DIRS)
    align_roots: list[Path] = []
    env_adirs = os.environ.get("FOCAL_ALIGNMENT_DIRS", "").strip()
    if env_adirs:
        for p in env_adirs.split(os.pathsep):
            if p.strip():
                align_roots.append(Path(p.strip()))
    try:
        with connect() as conn:
            arow = conn.execute("SELECT value FROM user_kv WHERE key = 'alignment_dirs'").fetchone()
            if arow and arow["value"]:
                parsed = json.loads(arow["value"])
                if isinstance(parsed, list):
                    for p in parsed:
                        if str(p).strip():
                            align_roots.append(Path(str(p).strip()))
    except Exception:
        pass

    for aroot in align_roots:
        if not aroot.is_dir():
            continue
        meta_files: list[Path] = []
        for pat in ("*_alignment_meta.csv", "*/*_alignment_meta.csv", "*/*/*_alignment_meta.csv"):
            meta_files.extend(sorted(aroot.glob(pat)))
        seen_mf: set[Path] = set()
        for mf in meta_files:
            if mf in seen_mf or not mf.is_file():
                continue
            seen_mf.add(mf)
            _assert_not_restricted(mf)
            try:
                with mf.open("r", encoding="utf-8", errors="replace") as mfh:
                    for r in csv.DictReader(mfh):
                        sid = (r.get("") or r.get("sample_id") or r.get("library_id") or "").strip().strip('"')
                        if not sid:
                            continue
                        tot = _clean_opt_int(r.get("total") or r.get("depth"))
                        mp = _clean_opt_int(
                            r.get("uniquely aligned")
                            or r.get("uniquely_aligned_reads")
                            or r.get("aligned_reads")
                            or r.get("mapped_counts")
                        )
                        tx = _clean_opt_int(r.get("transcript_counts") or r.get("transcript_count"))
                        _rec(sid, None, tot, mp, tx)
            except OSError:
                pass

    return reads_by_sid, reads_by_stt, mapped_by_sid, mapped_by_stt, tx_by_sid, tx_by_stt


def backfill_rnaseq_alignment_metrics() -> int:
    reads_sid, reads_stt, map_sid, map_stt, tx_sid, tx_stt = _discover_alignment_metrics()
    if not (reads_sid or reads_stt or map_sid or map_stt or tx_sid or tx_stt):
        return 0
    ts = now_iso()
    updated = 0
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, sample_id, stt, status, sequenced_reads, mapped_reads, transcripts_detected FROM rnaseq_libraries"
        ).fetchall()
        for r in rows:
            sid = r["sample_id"]
            stt = r["stt"]
            new_seq = r["sequenced_reads"]
            if new_seq is None and r["status"] == "sequenced":
                new_seq = reads_sid.get(sid) or (reads_stt.get(stt) if stt is not None else None)
            new_map = r["mapped_reads"]
            if new_map is None:
                new_map = map_sid.get(sid) or (map_stt.get(stt) if stt is not None else None)
            new_tx = r["transcripts_detected"]
            if new_tx is None:
                new_tx = tx_sid.get(sid) or (tx_stt.get(stt) if stt is not None else None)
            if (
                new_seq != r["sequenced_reads"]
                or new_map != r["mapped_reads"]
                or new_tx != r["transcripts_detected"]
            ):
                conn.execute(
                    """
                    UPDATE rnaseq_libraries
                    SET sequenced_reads = ?, mapped_reads = ?, transcripts_detected = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_seq, new_map, new_tx, ts, r["id"]),
                )
                updated += 1
    return updated


def _discover_rnaseq_enrichment() -> tuple[dict[str, int], dict[int, int], dict[str, set[str]], dict[str, set[int]]]:
    reads_by_sid: dict[str, int] = defaultdict(int)
    reads_by_stt: dict[int, int] = defaultdict(int)
    ana_sids: dict[str, set[str]] = defaultdict(set)
    ana_stts: dict[str, set[int]] = defaultdict(set)

    projects_dir = get_paths()["projects_dir"]
    if not projects_dir.is_dir():
        return reads_by_sid, reads_by_stt, ana_sids, ana_stts

    seq_csv = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "input" / "provenance" / "sequencing_runs" / "all_samples_sequenced.csv"
    if seq_csv.is_file():
        _assert_not_restricted(seq_csv)
        try:
            with seq_csv.open("r", encoding="utf-8", errors="replace") as fh:
                for sr in csv.DictReader(fh):
                    raw_r = (sr.get("reads") or "").strip()
                    if not raw_r:
                        continue
                    try:
                        rd = int(float(raw_r))
                    except ValueError:
                        continue
                    sid = (sr.get("sample_id") or "").strip()
                    dsid = (sr.get("demux_sample_id") or "").strip()
                    if sid:
                        reads_by_sid[sid] += rd
                    if dsid and dsid != sid:
                        reads_by_sid[dsid] += rd
                    tok = (
                        sid[:6]
                        if len(sid) >= 6 and sid[:6].isdigit()
                        else (dsid[:6] if len(dsid) >= 6 and dsid[:6].isdigit() else "")
                    )
                    if tok:
                        reads_by_stt[int(tok)] += rd
        except OSError:
            pass

    def _add_ana_id(pslug: str, raw_id: str) -> None:
        c = (raw_id or "").strip().strip('"')
        if not c:
            return
        ana_sids[pslug].add(c)
        if len(c) >= 6 and c[:6].isdigit():
            ana_stts[pslug].add(int(c[:6]))

    # Scan any user-configured external sequencing alignment output directories (stored in user_kv / env)
    align_roots: list[Path] = []
    env_adirs = os.environ.get("FOCAL_ALIGNMENT_DIRS", "").strip()
    if env_adirs:
        for p in env_adirs.split(os.pathsep):
            if p.strip():
                align_roots.append(Path(p.strip()))
    try:
        with connect() as conn:
            arow = conn.execute("SELECT value FROM user_kv WHERE key = 'alignment_dirs'").fetchone()
            if arow and arow["value"]:
                parsed = json.loads(arow["value"])
                if isinstance(parsed, list):
                    for p in parsed:
                        if str(p).strip():
                            align_roots.append(Path(str(p).strip()))
    except Exception:
        pass

    for aroot in align_roots:
        if not aroot.is_dir():
            continue
        meta_files: list[Path] = []
        for pat in ("*_alignment_meta.csv", "*/*_alignment_meta.csv", "*/*/*_alignment_meta.csv"):
            meta_files.extend(sorted(aroot.glob(pat)))
        seen_mf: set[Path] = set()
        for mf in meta_files:
            if mf in seen_mf or not mf.is_file():
                continue
            seen_mf.add(mf)
            _assert_not_restricted(mf)
            gc_cols: set[str] = set()
            for gf in mf.parent.glob("*_gene_counts.csv"):
                try:
                    with gf.open("r", encoding="utf-8", errors="replace") as gfh:
                        gc_cols.update(c.strip().strip('"') for c in next(csv.reader(gfh), [])[1:] if c.strip())
                except OSError:
                    pass
            try:
                with mf.open("r", encoding="utf-8", errors="replace") as mfh:
                    for r in csv.DictReader(mfh):
                        sid = (r.get("") or r.get("sample_id") or r.get("library_id") or "").strip().strip('"')
                        if not sid:
                            continue
                        tot = _clean_opt_int(str(r.get("total") or r.get("depth") or ""))
                        tcnt = _clean_opt_int(str(r.get("transcript_counts") or ""))
                        if tot:
                            reads_by_sid.setdefault(sid, tot)
                            if len(sid) >= 6 and sid[:6].isdigit():
                                reads_by_stt.setdefault(int(sid[:6]), tot)
                        if "CPB" in sid.upper() and (not gc_cols or sid in gc_cols) and (tcnt is None or tcnt >= 1000):
                            _add_ana_id("Nasal_Polyp", sid)
            except OSError:
                pass

    # 1. Unknown_Primary: prefer post-QC INCLUDE working set in input/discovery/metadata.csv (368 libs; SU002_B1 TUM dropped)
    up_meta = projects_dir / "Unknown_Primary" / "input" / "discovery" / "metadata.csv"
    up_counts = projects_dir / "Unknown_Primary" / "input" / "discovery" / "counts.csv"
    if up_meta.is_file():
        _assert_not_restricted(up_meta)
        try:
            with up_meta.open("r", encoding="utf-8", errors="replace") as fh:
                for r in csv.DictReader(fh):
                    sid = (r.get("") or r.get("library") or "").strip()
                    rem = (r.get("remark") or "").strip()
                    blk = (r.get("block_id") or "").strip()
                    dtype = (r.get("dissection_type") or "").strip().upper()
                    if not rem.startswith("INCLUDE"):
                        continue
                    if blk == "SU002_B1" and dtype == "TUM":
                        continue
                    _add_ana_id("Unknown_Primary", sid)
        except OSError:
            pass
    elif up_counts.is_file():
        _assert_not_restricted(up_counts)
        try:
            with up_counts.open("r", encoding="utf-8", errors="replace") as fh:
                for col in next(csv.reader(fh), [])[1:]:
                    _add_ana_id("Unknown_Primary", col)
        except OSError:
            pass

    # 2. Nasal_Polyp: prefer post-QC selected matrices in 2_bioinformatics/split/NP_AP_*_QC/, plus QC-passing prospective CPB rows
    np_lcm_qc = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "split" / "NP_AP_LCM_QC" / "NP_AP_LCM_selected_gene_counts.csv"
    np_bulk_qc = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "split" / "NP_AP_Bulk_QC" / "NP_AP_Bulk_selected_gene_counts.csv"
    np_raw_counts = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "input" / "gene_counts.csv"
    np_sources = [f for f in (np_lcm_qc, np_bulk_qc) if f.is_file()] or ([np_raw_counts] if np_raw_counts.is_file() else [])
    for cf in np_sources:
        _assert_not_restricted(cf)
        try:
            with cf.open("r", encoding="utf-8", errors="replace") as fh:
                for col in next(csv.reader(fh), [])[1:]:
                    _add_ana_id("Nasal_Polyp", col)
        except OSError:
            pass
    np_meta_draft = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "input" / "metadata_draft.csv"
    if np_meta_draft.is_file():
        _assert_not_restricted(np_meta_draft)
        try:
            with np_meta_draft.open("r", encoding="utf-8", errors="replace") as fh:
                for r in csv.DictReader(fh):
                    blk = (r.get("block_id") or "").strip()
                    lid = (r.get("library_id") or "").strip()
                    tcnt = _clean_opt_int(str(r.get("transcript_counts") or ""))
                    if blk.upper().startswith("CPB") and lid and (tcnt is None or tcnt >= 1000):
                        _add_ana_id("Nasal_Polyp", lid)
        except OSError:
            pass

    # 3. Sinonasal_Malignancies, Sequencing_First, Liposarcoma
    known_count_relpaths: dict[str, list[str]] = {
        "Sinonasal_Malignancies": [
            "2_bioinformatics/input/cohort/bulk/bulk_gene_counts.csv",
            "2_bioinformatics/input/cohort/lcm/lcm_gene_counts.csv",
        ],
        "Sequencing_First": ["2_bioinformatics/input/NPC_Diagnostic/gene_counts.csv"],
        "Liposarcoma": [
            "2_lpsscore/data/NUS/blinded_gene_counts.csv",
            "2_lpsscore/data/NUS/bulk_lcm_gene_counts.csv",
        ],
    }
    for pslug, rels in known_count_relpaths.items():
        for rel in rels:
            cf = projects_dir / pslug / rel
            if not cf.is_file():
                continue
            _assert_not_restricted(cf)
            try:
                with cf.open("r", encoding="utf-8", errors="replace") as fh:
                    hdr = next(csv.reader(fh), [])
                for col in hdr[1:]:
                    _add_ana_id(pslug, col)
            except OSError:
                pass

    ip_meta = projects_dir / "Inverted_Papilloma" / "2_final_analysis" / "input" / "sample_metadata.csv"
    if ip_meta.is_file():
        _assert_not_restricted(ip_meta)
        try:
            with ip_meta.open("r", encoding="utf-8", errors="replace") as fh:
                for r in csv.DictReader(fh):
                    lid = (r.get("library_id") or "").strip()
                    if lid:
                        ana_sids["Inverted_Papilloma"].add(lid)
                        if lid.isdigit():
                            ana_stts["Inverted_Papilloma"].add(int(lid))
        except OSError:
            pass

    return reads_by_sid, reads_by_stt, ana_sids, ana_stts


def _load_np_clinical_groups(projects_dir: Path) -> dict[str, str]:
    if not projects_dir.is_dir():
        return {}
    clin_dir = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "input" / "clinical"
    if not clin_dir.is_dir():
        return {}
    out: dict[str, str] = {}
    target = clin_dir / "Deidentified_NP_Clinical Info.xlsx"
    if target.is_file():
        _assert_not_restricted(target)
        try:
            for r in parse_xlsx_bytes(target.read_bytes()):
                sid = (r.get("sample_id") or r.get("block_id") or "").strip()
                grp = (r.get("group") or "").strip().upper()
                if sid and grp:
                    out[sid] = grp
        except Exception:
            pass
    # Histology Finding.xlsx holds the confirmed pathology group calls (overrides clinical sheet discrepancies)
    histo = clin_dir / "Histology Finding.xlsx"
    if histo.is_file():
        _assert_not_restricted(histo)
        try:
            for r in parse_xlsx_bytes(histo.read_bytes()):
                sid = (r.get("Decoded ID") or r.get("sample_id") or r.get("block_id") or "").strip()
                grp = (r.get("NP/IP/AP") or r.get("group") or "").strip().upper()
                if sid and grp:
                    out[sid] = grp
        except Exception:
            pass
    # Per-user manual clinical group overrides stored in gitignored user_kv
    try:
        with connect() as conn:
            orow = conn.execute("SELECT value FROM user_kv WHERE key = 'clinical_group_overrides'").fetchone()
            if orow and orow["value"]:
                overrides = json.loads(orow["value"])
                if isinstance(overrides, dict):
                    for sid, grp in overrides.items():
                        s_clean = str(sid).strip()
                        g_clean = str(grp).strip().upper()
                        if s_clean and g_clean:
                            out[s_clean] = g_clean
    except Exception:
        pass
    return out


def reconcile_np_clinical_blocks() -> dict[str, int]:
    projects_dir = get_paths()["projects_dir"]
    clin_groups = _load_np_clinical_groups(projects_dir)
    reads_by_sid, reads_by_stt, ana_sids, ana_stts = _discover_rnaseq_enrichment()
    ts = now_iso()

    removed_legacy = 0
    reattributed_ip = 0
    reattributed_sn = 0
    removed_other = 0
    tagged_np_ap = 0
    tagged_cpb = 0

    with connect() as conn:
        existing_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()}
        if "Nasal_Polyp" not in existing_slugs:
            return {"removed_legacy": 0, "reattributed_ip": 0, "removed_other": 0, "tagged_np_ap": 0, "tagged_cpb": 0}

        np_rows = conn.execute(
            "SELECT id, sample_id, stt, block_id, cohort, lib_type, compartment, sequenced_reads, in_analysis FROM rnaseq_libraries WHERE project_slug = 'Nasal_Polyp'"
        ).fetchall()

        for r in np_rows:
            lid = r["id"]
            bid = (r["block_id"] or "").strip()
            comp = (r["compartment"] or "").strip().upper()
            sid = r["sample_id"]
            stt = r["stt"]

            # 1. Remove old-cohort *NP suffix blocks (e.g. 224NP) and duplicate CPB*-2 blocks (CPB015-2, CPB017-2)
            if LEGACY_NP_SUFFIX_RE.match(bid) or DUPLICATE_CPB_BLOCK_RE.match(bid):
                conn.execute("DELETE FROM rnaseq_libraries WHERE id = ?", (lid,))
                removed_legacy += 1
                continue

            # 2. Retain CPB* prospective cohort blocks under Nasal_Polyp & enrich alignment/QC usability
            if bid.upper().startswith("CPB"):
                in_cpb_ana = (
                    1
                    if (sid in ana_sids.get("Nasal_Polyp", set()) or (stt is not None and stt in ana_stts.get("Nasal_Polyp", set())))
                    else int(r["in_analysis"] or 0)
                )
                seq_reads = r["sequenced_reads"]
                if seq_reads is None:
                    seq_reads = reads_by_sid.get(sid) or (reads_by_stt.get(stt) if stt is not None else None)
                if r["cohort"] != "Prospective" or int(r["in_analysis"] or 0) != in_cpb_ana or seq_reads != r["sequenced_reads"]:
                    conn.execute(
                        "UPDATE rnaseq_libraries SET cohort = 'Prospective', in_analysis = ?, sequenced_reads = ?, updated_at = ? WHERE id = ?",
                        (in_cpb_ana, seq_reads, ts, lid),
                    )
                tagged_cpb += 1
                continue

            if not clin_groups:
                continue

            grp = clin_groups.get(bid, "")
            if grp in ("NP", "AP"):
                if r["cohort"] != grp:
                    conn.execute(
                        "UPDATE rnaseq_libraries SET cohort = ?, updated_at = ? WHERE id = ?",
                        (grp, ts, lid),
                    )
                tagged_np_ap += 1
            elif (grp in ("IP", "SCC-IP") or comp in ("PAPILLOMA", "HYPERPLASTIC")) and "Inverted_Papilloma" in existing_slugs:
                in_ip_ana = (
                    1
                    if (sid in ana_sids.get("Inverted_Papilloma", set()) or (stt is not None and stt in ana_stts.get("Inverted_Papilloma", set())))
                    else 0
                )
                conn.execute(
                    "UPDATE rnaseq_libraries SET project_slug = 'Inverted_Papilloma', cohort = ?, in_analysis = ?, updated_at = ? WHERE id = ?",
                    (grp or "IP", in_ip_ana, ts, lid),
                )
                reattributed_ip += 1
            elif grp in ("MALIGNANT", "SCC-DN", "SCC_DN") and "Sinonasal_Malignancies" in existing_slugs:
                in_sn_ana = (
                    1
                    if (sid in ana_sids.get("Sinonasal_Malignancies", set()) or (stt is not None and stt in ana_stts.get("Sinonasal_Malignancies", set())))
                    else 0
                )
                conn.execute(
                    "UPDATE rnaseq_libraries SET project_slug = 'Sinonasal_Malignancies', cohort = '', in_analysis = ?, updated_at = ? WHERE id = ?",
                    (in_sn_ana, ts, lid),
                )
                reattributed_sn += 1
            else:
                conn.execute("DELETE FROM rnaseq_libraries WHERE id = ?", (lid,))
                removed_other += 1

        # Restore any confirmed histology NP/AP blocks that were previously moved to Inverted_Papilloma
        if clin_groups and "Inverted_Papilloma" in existing_slugs:
            ip_rows = conn.execute(
                "SELECT id, sample_id, stt, block_id, compartment FROM rnaseq_libraries WHERE project_slug = 'Inverted_Papilloma'"
            ).fetchall()
            for r in ip_rows:
                bid = (r["block_id"] or "").strip()
                comp = (r["compartment"] or "").strip().upper()
                grp = clin_groups.get(bid, "")
                if grp in ("NP", "AP") and comp not in ("PAPILLOMA", "HYPERPLASTIC"):
                    sid = r["sample_id"]
                    stt = r["stt"]
                    in_np_ana = (
                        1
                        if (sid in ana_sids.get("Nasal_Polyp", set()) or (stt is not None and stt in ana_stts.get("Nasal_Polyp", set())))
                        else 0
                    )
                    conn.execute(
                        "UPDATE rnaseq_libraries SET project_slug = 'Nasal_Polyp', cohort = ?, in_analysis = ?, updated_at = ? WHERE id = ?",
                        (grp, in_np_ana, ts, r["id"]),
                    )
                    tagged_np_ap += 1

        # Normalize Nasal_Polyp stromal compartment label (IMMUNE -> STROMAL)
        conn.execute(
            """
            UPDATE rnaseq_libraries
            SET compartment = 'STROMAL', updated_at = ?
            WHERE project_slug = 'Nasal_Polyp' AND lib_type = 'LCM' AND UPPER(compartment) = 'IMMUNE'
            """,
            (ts,),
        )

        # Clean orphaned per-block checklist entries in Nasal_Polyp
        conn.execute(
            """
            DELETE FROM rnaseq_block_status
            WHERE project_slug = 'Nasal_Polyp'
              AND block_id NOT IN (SELECT DISTINCT block_id FROM rnaseq_libraries WHERE project_slug = 'Nasal_Polyp')
            """
        )

        # Refresh observed LCM compartments for Nasal_Polyp & Inverted_Papilloma
        for pslug in ("Nasal_Polyp", "Inverted_Papilloma", "Sinonasal_Malignancies"):
            if pslug not in existing_slugs:
                continue
            crows = conn.execute(
                "SELECT compartment, COUNT(*) AS c FROM rnaseq_libraries WHERE project_slug = ? AND lib_type = 'LCM' AND compartment != '' AND compartment != 'BULK' GROUP BY compartment ORDER BY c DESC, compartment ASC",
                (pslug,),
            ).fetchall()
            if crows:
                obs = [cr["compartment"] for cr in crows]
                if pslug == "Nasal_Polyp":
                    pref = ["STROMAL", "EPITHELIAL", "SEROMUCOGLAND"]
                    obs = [c for c in pref if c in obs] + [c for c in obs if c not in pref]
                conn.execute(
                    "UPDATE projects SET compartments_json = ?, updated_at = ? WHERE slug = ?",
                    (json.dumps(obs), ts, pslug),
                )

    return {
        "removed_legacy": removed_legacy,
        "reattributed_ip": reattributed_ip,
        "reattributed_sn": reattributed_sn,
        "removed_other": removed_other,
        "tagged_np_ap": tagged_np_ap,
        "tagged_cpb": tagged_cpb,
    }


def _pick_col(row: dict[str, Any], *names: str) -> str:
    lower_map = {k.lower().strip(): v for k, v in row.items() if k}
    for n in names:
        if n in row and row[n] is not None:
            return str(row[n]).strip()
        low = n.lower().strip()
        if low in lower_map and lower_map[low] is not None:
            return str(lower_map[low]).strip()
    return ""


def import_rnaseq_data(
    data: bytes,
    filename: str = "",
    default_project_slug: str = "",
    auto_create_projects: bool = True,
) -> dict[str, Any]:
    rows = parse_tabular_upload(data, filename=filename)
    if not rows:
        raise ValueError("Uploaded file contains no library rows")

    reads_by_sid, reads_by_stt, ana_sids, ana_stts = _discover_rnaseq_enrichment()
    ts = now_iso()

    upserted = 0
    lcm_cnt = 0
    bulk_cnt = 0
    seq_cnt = 0
    prep_cnt = 0
    hold_cnt = 0
    skipped = 0
    projects_touched: set[str] = set()
    observed_comps: dict[str, Counter[str]] = defaultdict(Counter)

    with connect() as conn:
        existing_projs: dict[str, str] = {}
        for pr in conn.execute("SELECT slug, name FROM projects").fetchall():
            existing_projs[pr["slug"].lower()] = pr["slug"]
            existing_projs[pr["name"].lower().replace(" ", "_")] = pr["slug"]
            existing_projs[pr["name"].lower()] = pr["slug"]

        def _resolve_proj(raw_code: str, raw_cohort: str) -> tuple[str, str]:
            code_up = raw_code.strip().upper()
            cohort_up = raw_cohort.strip().upper()
            if code_up in RNASEQ_PROJECT_CODE_MAP:
                mapped_slug, mapped_cohort = RNASEQ_PROJECT_CODE_MAP[code_up]
                return mapped_slug, (cohort_up or mapped_cohort)
            if raw_code.strip():
                key = raw_code.strip().lower()
                key_u = key.replace(" ", "_")
                if key in existing_projs:
                    return existing_projs[key], cohort_up
                if key_u in existing_projs:
                    return existing_projs[key_u], cohort_up
                if auto_create_projects:
                    slug = re.sub(r"[^A-Za-z0-9_\-]+", "_", raw_code.strip()).strip("_")
                    return slug, cohort_up
            return default_project_slug.strip(), cohort_up

        for row in rows:
            sample_id = _pick_col(row, "sample_ID", "sample_id", "library_id")
            block_id = _pick_col(row, "sample_block", "block_id", "block")
            if not sample_id or not block_id or "/" in block_id or "\\" in block_id or SURGICAL_BLOCK_RE.match(block_id):
                skipped += 1
                continue

            raw_proj = _pick_col(row, "project", "project_slug")
            raw_cohort = _pick_col(row, "cohort", "subgroup")
            pslug, cohort = _resolve_proj(raw_proj, raw_cohort)
            if not pslug:
                skipped += 1
                continue

            if pslug.lower() not in existing_projs:
                if not auto_create_projects:
                    skipped += 1
                    continue
                disp_name = pslug.replace("_", " ")
                conn.execute(
                    """
                    INSERT INTO projects (slug, name, compartments_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(slug) DO NOTHING
                    """,
                    (pslug, disp_name, json.dumps(["ROI"]), ts),
                )
                existing_projs[pslug.lower()] = pslug

            input_type = _pick_col(row, "input_type")
            raw_lib_type = _pick_col(row, "lib_type", "type").upper()
            if raw_lib_type in RNASEQ_TYPES:
                lib_type = raw_lib_type
            elif input_type == "pre_isolated_RNA":
                lib_type = "BULK"
            else:
                lib_type = "LCM"
            if not input_type:
                input_type = "pre_isolated_RNA" if lib_type == "BULK" else "FFPE_tissue_block_sections"

            raw_comp = _pick_col(row, "dissection_index", "compartment", "roi").upper()
            if lib_type == "BULK" and raw_comp in ("", "NA"):
                compartment = "BULK"
            else:
                compartment = raw_comp or ("BULK" if lib_type == "BULK" else "ROI")

            raw_pool = _pick_col(row, "Pooling#", "pooling_date", "pooling")
            raw_status = _pick_col(row, "status").lower()
            if raw_status in RNASEQ_STATUSES:
                status = raw_status
                pooling_date = "" if raw_pool.upper() == "NA" else raw_pool
            else:
                if not raw_pool:
                    status = "prepped"
                    pooling_date = ""
                elif raw_pool.upper() in ("NA", "N/A", "#N/A"):
                    status = "hold"
                    pooling_date = ""
                else:
                    status = "sequenced"
                    pooling_date = raw_pool

            stt = _clean_opt_int(_pick_col(row, "STT", "stt"))
            if stt is None and len(sample_id) >= 6 and sample_id[:6].isdigit():
                stt = int(sample_id[:6])

            seq_reads = _clean_opt_int(_pick_col(row, "sequenced_reads", "reads"))
            if seq_reads is None and status == "sequenced":
                seq_reads = reads_by_sid.get(sample_id) or (reads_by_stt.get(stt) if stt is not None else None)

            raw_ana = _pick_col(row, "in_analysis").lower()
            if raw_ana in ("1", "true", "yes", "y"):
                in_ana = 1
            elif raw_ana in ("0", "false", "no", "n"):
                in_ana = 0
            else:
                in_ana = (
                    1
                    if (sample_id in ana_sids.get(pslug, set()) or (stt is not None and stt in ana_stts.get(pslug, set())))
                    else 0
                )

            pcr_idx = _pick_col(row, "index", "pcr_index")
            if pcr_idx.upper() == "NA":
                pcr_idx = ""
            batch_no = _pick_col(row, "batch_no", "batch_id", "batch")
            if batch_no.upper() == "NA":
                batch_no = ""
            prot_ver = _pick_col(row, "protocol_version")
            if prot_ver.upper() == "NA":
                prot_ver = ""

            raw_qpcr = _pick_col(row, "qPCR_conc_nM", "qpcr_nm")
            qpcr_val = _clean_opt_float(raw_qpcr)
            row_notes = _pick_col(row, "notes")
            if qpcr_val is None and raw_qpcr and raw_qpcr.upper() not in ("NA", "N/A", "#N/A", "-"):
                tag = f"qPCR: {raw_qpcr}"
                row_notes = f"{row_notes}; {tag}".strip("; ") if row_notes and tag not in row_notes else (row_notes or tag)

            conn.execute(
                """
                INSERT INTO rnaseq_libraries (
                    project_slug, cohort, stt, sample_id, lib_type, input_type,
                    block_id, block_year, compartment, status, prep_date,
                    protocol_version, batch_no, area, pcr_index, ts4200_pct,
                    fragment_bp, qpcr_nm, pooling_date, sequenced_reads,
                    in_analysis, old_id, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sample_id) DO UPDATE SET
                    project_slug=excluded.project_slug,
                    cohort=excluded.cohort,
                    stt=excluded.stt,
                    lib_type=excluded.lib_type,
                    input_type=excluded.input_type,
                    block_id=excluded.block_id,
                    block_year=excluded.block_year,
                    compartment=excluded.compartment,
                    status=excluded.status,
                    prep_date=excluded.prep_date,
                    protocol_version=excluded.protocol_version,
                    batch_no=excluded.batch_no,
                    area=excluded.area,
                    pcr_index=excluded.pcr_index,
                    ts4200_pct=excluded.ts4200_pct,
                    fragment_bp=excluded.fragment_bp,
                    qpcr_nm=excluded.qpcr_nm,
                    pooling_date=excluded.pooling_date,
                    sequenced_reads=COALESCE(excluded.sequenced_reads, rnaseq_libraries.sequenced_reads),
                    in_analysis=excluded.in_analysis,
                    old_id=CASE WHEN excluded.old_id != '' THEN excluded.old_id ELSE rnaseq_libraries.old_id END,
                    notes=CASE WHEN excluded.notes != '' THEN excluded.notes ELSE rnaseq_libraries.notes END,
                    updated_at=excluded.updated_at
                """,
                (
                    pslug,
                    cohort,
                    stt,
                    sample_id,
                    lib_type,
                    input_type,
                    block_id,
                    _clean_opt_int(_pick_col(row, "block_year")),
                    compartment,
                    status,
                    _pick_col(row, "date", "prep_date"),
                    prot_ver,
                    batch_no,
                    _clean_opt_float(_pick_col(row, "microdissected_area_total", "area")),
                    pcr_idx,
                    _clean_opt_float(_pick_col(row, "TS4200_integrated_area_%", "ts4200_pct")),
                    _clean_opt_float(_pick_col(row, "average_fragment_size", "fragment_bp")),
                    qpcr_val,
                    pooling_date,
                    seq_reads,
                    in_ana,
                    _pick_col(row, "old_id"),
                    row_notes,
                    ts,
                ),
            )

            upserted += 1
            projects_touched.add(pslug)
            if lib_type == "BULK":
                bulk_cnt += 1
            else:
                lcm_cnt += 1
                if compartment and compartment != "BULK":
                    observed_comps[pslug][compartment] += 1
            if status == "sequenced":
                seq_cnt += 1
            elif status == "prepped":
                prep_cnt += 1
            else:
                hold_cnt += 1

        # Refresh project compartments_json from actual observed LCM compartments
        for pslug, comp_counter in observed_comps.items():
            ordered_comps = [c for c, _ in comp_counter.most_common()]
            if ordered_comps:
                conn.execute(
                    "UPDATE projects SET compartments_json = ?, updated_at = ? WHERE slug = ?",
                    (json.dumps(ordered_comps), ts, pslug),
                )

    reconcile_np_clinical_blocks()
    backfill_rnaseq_alignment_metrics()

    return {
        "libraries_upserted": upserted,
        "lcm_count": lcm_cnt,
        "bulk_count": bulk_cnt,
        "sequenced_count": seq_cnt,
        "prepped_count": prep_cnt,
        "hold_count": hold_cnt,
        "rows_skipped": skipped,
        "projects_touched": sorted(projects_touched),
    }


def export_rnaseq_csv(
    project_slug: str | None = None,
    lib_type: str | None = None,
    cohort: str | None = None,
    status_filter: str | None = None,
    compartment: str | None = None,
    batch_no: str | None = None,
    search: str | None = None,
) -> str:
    view = get_rnaseq_view(
        project_slug=project_slug,
        lib_type=lib_type,
        cohort=cohort,
        status_filter=status_filter,
        compartment=compartment,
        batch_no=batch_no,
        search=search,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "project_slug",
            "cohort",
            "stt",
            "sample_id",
            "lib_type",
            "input_type",
            "block_id",
            "block_year",
            "compartment",
            "status",
            "prep_date",
            "protocol_version",
            "batch_no",
            "area",
            "pcr_index",
            "ts4200_pct",
            "fragment_bp",
            "qpcr_nm",
            "pooling_date",
            "sequenced_reads",
            "mapped_reads",
            "transcripts_detected",
            "in_analysis",
            "old_id",
            "notes",
        ]
    )
    for lib in view["libraries"]:
        writer.writerow(
            [
                lib["project_slug"],
                lib["cohort"],
                lib["stt"] if lib["stt"] is not None else "",
                lib["sample_id"],
                lib["lib_type"],
                lib["input_type"],
                lib["block_id"],
                lib["block_year"] if lib["block_year"] is not None else "",
                lib["compartment"],
                lib["status"],
                lib["prep_date"],
                lib["protocol_version"],
                lib["batch_no"],
                lib["area"] if lib["area"] is not None else "",
                lib["pcr_index"],
                lib["ts4200_pct"] if lib["ts4200_pct"] is not None else "",
                lib["fragment_bp"] if lib["fragment_bp"] is not None else "",
                round(lib["qpcr_nm"], 3) if lib["qpcr_nm"] is not None else "",
                lib["pooling_date"],
                lib["sequenced_reads"] if lib["sequenced_reads"] is not None else "",
                lib.get("mapped_reads") if lib.get("mapped_reads") is not None else "",
                lib.get("transcripts_detected") if lib.get("transcripts_detected") is not None else "",
                1 if lib["in_analysis"] else 0,
                lib["old_id"],
                lib["notes"],
            ]
        )
    return buf.getvalue()


def export_project_block_summary_csv(project_slug: str, cohort: str | None = None) -> str:
    summary = get_project_rnaseq_summary(project_slug=project_slug, cohort=cohort)
    cols = summary["compartment_columns"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "project_slug",
            "patient_id",
            "patient_type",
            "block_year",
            "dissection_queue",
            "complete",
            *[f"{c}_usable" for c in cols],
            *[f"{c}_recorded" for c in cols],
            "remark",
        ]
    )
    for pat in summary["patients"]:
        cmap = pat["compartment_map"]
        dq = pat.get("dissection_queue") or {}
        dq_str = ", ".join(
            f"{cnt} {'EPI' if area == 'EPITHELIAL' else area}" for area, cnt in dq.items()
        )
        if dq_str and pat.get("dissection_priority"):
            dq_str = f"[PRIORITY] {dq_str}"
        writer.writerow(
            [
                summary["project_slug"],
                pat["block_id"],
                pat["cohort"],
                pat["block_year"] if pat["block_year"] is not None else "",
                dq_str,
                "complete" if pat["dissection_complete"] else "incomplete",
                *[cmap.get(c, {}).get("in_analysis", 0) for c in cols],
                *[cmap.get(c, {}).get("prepared", 0) for c in cols],
                pat["remark"],
            ]
        )
    return buf.getvalue()


# --- LCM Dissection Record (.xlsx / .csv) -> Smart-3SEQ2 Bench Task ---

_DISSECT_PLACEHOLDER_SRC_RE = re.compile(r"^(?:0|\d+_sample_source|sample[_\s]*source)$", re.IGNORECASE)
_DISSECT_PLACEHOLDER_TGT_RE = re.compile(r"^(?:0|\d+_target_section|target[_\s]*section)$", re.IGNORECASE)
_DISSECT_PLACEHOLDER_TNUM_RE = re.compile(r"^(?:0|\d+_tube_number)$", re.IGNORECASE)
_DISSECT_DEFAULT_STRIP_RE = re.compile(r"^(\d+)_strip_label$", re.IGNORECASE)
_DISSECT_DEFAULT_REMARK_RE = re.compile(r"^remark\s*\d+$", re.IGNORECASE)


def _norm_strip_label(raw: str, fallback_idx: int) -> str:
    s = (raw or "").strip()
    m = _DISSECT_DEFAULT_STRIP_RE.match(s)
    if m:
        return f"Strip {int(m.group(1))}"
    return s or f"Strip {fallback_idx}"


def _norm_tube_num(raw: str) -> str:
    s = (raw or "").strip()
    if not s or _DISSECT_PLACEHOLDER_TNUM_RE.match(s):
        return ""
    try:
        f = float(s)
        if f.is_integer() and f > 0:
            return str(int(f))
    except ValueError:
        pass
    return s


def _canon_dissect_comp(raw: str) -> str:
    u = (raw or "").strip().upper()
    if u in ("STROMA", "STROMAL", "IMMUNE"):
        return "STROMAL"
    if u in ("EPI", "EPITHELIUM", "EPITHELIAL"):
        return "EPITHELIAL"
    if u in ("SMG", "GLAND", "SEROMUCOGLAND", "SEROMUCOUS"):
        return "SEROMUCOGLAND"
    return u


def _short_dissect_comp(raw: str) -> str:
    u = (raw or "").strip().upper()
    if u in ("EPITHELIAL", "EPITHELIUM"):
        return "EPI"
    if u in ("SEROMUCOGLAND", "SEROMUCOUS"):
        return "SMG"
    if u == "STROMAL":
        return "STROMA"
    return u or "ROI"


def _extract_tubes_from_strip_matrix(matrix: list[list[str]]) -> list[dict[str, Any]]:
    strip_starts = [
        idx for idx, row in enumerate(matrix)
        if row and row[0].strip().lower() == "strip label"
    ]
    if not strip_starts:
        return []

    tubes: list[dict[str, Any]] = []
    for s_ord, start_i in enumerate(strip_starts, start=1):
        end_i = strip_starts[s_ord] if s_ord < len(strip_starts) else len(matrix)
        hdr_row = matrix[start_i]
        strip_label = _norm_strip_label(hdr_row[1] if len(hdr_row) > 1 else "", s_ord)

        sources = [""] * 8
        targets = [""] * 8
        letters = list("ABCDEFGH")
        tnums = [""] * 8
        tot_areas: list[float | None] = [None] * 8
        frag_sums = [0.0] * 8
        frag_counts = [0] * 8
        remarks = [""] * 8

        for r in matrix[start_i + 1 : end_i]:
            if not r:
                continue
            key = r[0].strip().lower()
            cells = [r[c].strip() if c < len(r) else "" for c in range(1, 9)]
            if key == "sample source":
                sources = cells
            elif key == "target section":
                targets = cells
            elif key == "tube":
                letters = [cells[i] or "ABCDEFGH"[i] for i in range(8)]
            elif key == "tube number":
                tnums = cells
            elif key == "total fragment area":
                tot_areas = [_clean_opt_float(cells[i]) for i in range(8)]
            elif key.isdigit():
                for i in range(8):
                    fv = _clean_opt_float(cells[i])
                    if fv is not None and fv > 0:
                        frag_sums[i] += fv
                        frag_counts[i] += 1
            elif key in ("remark", "remarks"):
                remarks = cells

        for i in range(8):
            src = sources[i].strip()
            tgt = targets[i].strip()
            if _DISSECT_PLACEHOLDER_SRC_RE.match(src):
                src = ""
            if _DISSECT_PLACEHOLDER_TGT_RE.match(tgt):
                tgt = ""
            if not src:
                continue
            area_val = tot_areas[i] if (tot_areas[i] is not None and tot_areas[i] > 0) else (frag_sums[i] if frag_sums[i] > 0 else 0.0)
            area_clean: int | float = int(round(area_val)) if float(area_val).is_integer() else round(float(area_val), 1)
            rem = "" if _DISSECT_DEFAULT_REMARK_RE.match(remarks[i]) else remarks[i]
            tubes.append(
                {
                    "strip_index": s_ord,
                    "strip_label": strip_label,
                    "tube_order": letters[i] or "ABCDEFGH"[i],
                    "tube_number": _norm_tube_num(tnums[i]),
                    "sample_source": src,
                    "target_section": tgt,
                    "sample_id": f"{src}_{tgt}" if tgt else src,
                    "area": area_clean,
                    "fragments": frag_counts[i] or (1 if area_clean else 0),
                    "remark": rem,
                }
            )
    return tubes


def _extract_tubes_from_tabular_rows(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    tubes: list[dict[str, Any]] = []
    last_strip = "Strip 1"
    strip_seen: dict[str, int] = {}
    for row in rows:
        raw_strip = _pick_col(row, "Strip Label", "strip_label", "strip")
        if raw_strip:
            last_strip = _norm_strip_label(raw_strip, len(strip_seen) + 1)
        strip_idx = strip_seen.setdefault(last_strip, len(strip_seen) + 1)

        src = _pick_col(row, "Sample Source", "sample_source", "block_id", "sample_block")
        tgt = _pick_col(row, "Target Section", "target_section", "compartment", "dissection_index")
        if _DISSECT_PLACEHOLDER_SRC_RE.match(src):
            src = ""
        if _DISSECT_PLACEHOLDER_TGT_RE.match(tgt):
            tgt = ""
        if not src:
            continue

        tord = _pick_col(row, "Tube Order", "tube_order", "Tube", "tube")
        tnum = _norm_tube_num(_pick_col(row, "Tube Number", "tube_number"))
        area_f = _clean_opt_float(_pick_col(row, "Total Fragment Area", "total_fragment_area", "area")) or 0.0
        area_clean: int | float = int(round(area_f)) if float(area_f).is_integer() else round(float(area_f), 1)
        raw_rem = _pick_col(row, "Remark", "Remarks", "remark", "notes")
        rem = "" if _DISSECT_DEFAULT_REMARK_RE.match(raw_rem) else raw_rem
        tubes.append(
            {
                "strip_index": strip_idx,
                "strip_label": last_strip,
                "tube_order": tord,
                "tube_number": tnum,
                "sample_source": src,
                "target_section": tgt,
                "sample_id": f"{src}_{tgt}" if tgt else src,
                "area": area_clean,
                "fragments": 1 if area_clean else 0,
                "remark": rem,
            }
        )
    return tubes


def _resolve_smart3seq_lmd_protocol() -> tuple[str, str]:
    from . import markdown_sop

    prots = markdown_sop.list_protocols()
    for p in prots:
        if p["slug"] == "smart_3seq2_lmd_tissue":
            return p["slug"], p["title"]
    for p in prots:
        hay = f"{p['slug']} {p['title']}".lower()
        if "smart" in hay and "3seq" in hay and any(k in hay for k in ("microdissect", "lmd", "lcm", "tissue")):
            return p["slug"], p["title"]
    for p in prots:
        hay = f"{p['slug']} {p['title']}".lower()
        if "smart" in hay and "3seq" in hay:
            return p["slug"], p["title"]
    return "smart_3seq2_lmd_tissue", "Smart-3SEQ2 — Microdissected Tissue"


def parse_dissection_record(data: bytes, filename: str = "") -> dict[str, Any]:
    if not data:
        raise ValueError("Uploaded dissection record is empty")

    tubes: list[dict[str, Any]] = []
    is_xlsx = filename.lower().endswith(".xlsx") or data[:4] == b"PK\x03\x04"
    if is_xlsx:
        matrices = _xlsx_sheets_matrices(data)
        for mat in matrices:
            tubes = _extract_tubes_from_strip_matrix(mat)
            if tubes:
                break
        if not tubes:
            for mat in matrices:
                if not mat:
                    continue
                hdrs = [h.strip() for h in mat[0]]
                trows = [
                    {hdrs[i]: (r[i] if i < len(r) else "") for i in range(len(hdrs)) if hdrs[i]}
                    for r in mat[1:]
                    if any(r)
                ]
                tubes = _extract_tubes_from_tabular_rows(trows)
                if tubes:
                    break
    else:
        tubes = _extract_tubes_from_tabular_rows(parse_tabular_upload(data, filename=filename))

    if not tubes:
        raise ValueError("No filled dissection tubes found in this sheet (only blank or template placeholder rows)")

    # Match Sample Source IDs against known project blocks & open Dissection Queue
    with connect() as conn:
        proj_names = {
            r["slug"]: r["name"]
            for r in conn.execute("SELECT slug, name FROM projects WHERE archived = 0").fetchall()
        }
        known_blocks = conn.execute(
            """
            SELECT DISTINCT project_slug, block_id FROM rnaseq_libraries
            UNION
            SELECT DISTINCT project_slug, block_id FROM rnaseq_block_status
            UNION
            SELECT DISTINCT project_slug, block_id FROM lcm_blocks
            """
        ).fetchall()
        q_rows = conn.execute(
            """
            SELECT project_slug, block_id, dissection_queue_json
            FROM rnaseq_block_status
            WHERE dissection_queue_json != '' AND dissection_queue_json != '{}'
            """
        ).fetchall()

    active_blocks = [(r["project_slug"], r["block_id"]) for r in known_blocks if r["project_slug"] in proj_names]
    open_queues: dict[tuple[str, str], dict[str, int]] = {}
    for qr in q_rows:
        if qr["project_slug"] not in proj_names:
            continue
        try:
            qd = {str(k).upper(): int(v) for k, v in json.loads(qr["dissection_queue_json"]).items() if int(v) > 0}
        except Exception:
            qd = {}
        if qd:
            open_queues[(qr["project_slug"], qr["block_id"])] = qd

    def _match_source(src: str) -> tuple[str, str] | None:
        sl = src.lower()
        exact = [kb for kb in active_blocks if kb[1].lower() == sl]
        if len(exact) == 1:
            return exact[0]
        suf = [kb for kb in active_blocks if kb[1].lower().endswith(sl)]
        if len(suf) == 1:
            return suf[0]
        # Prefer block with an open dissection queue if multiple projects share suffix
        suf_q = [kb for kb in suf if kb in open_queues]
        if len(suf_q) == 1:
            return suf_q[0]
        return exact[0] if exact else None

    proj_votes: Counter[str] = Counter()
    source_order: list[str] = []
    source_targets: dict[str, list[str]] = defaultdict(list)
    source_match_map: dict[str, tuple[str, str] | None] = {}

    for t in tubes:
        src = t["sample_source"]
        if src not in source_match_map:
            source_order.append(src)
            m = _match_source(src)
            source_match_map[src] = m
        if source_match_map[src]:
            proj_votes[source_match_map[src][0]] += 1
        source_targets[src].append(t["target_section"] or "ROI")

    detected_proj_slug = proj_votes.most_common(1)[0][0] if proj_votes else ""
    detected_proj_name = proj_names.get(detected_proj_slug, "")

    source_groups: list[dict[str, Any]] = []
    summary_chunks: list[str] = []
    queue_deductions: list[dict[str, Any]] = []
    matched_queue_captures = 0

    for src in source_order:
        t_counts: dict[str, int] = {}
        for tg in source_targets[src]:
            t_counts[tg] = t_counts.get(tg, 0) + 1
        match_pair = source_match_map[src]
        source_groups.append(
            {
                "sample_source": src,
                "project_slug": match_pair[0] if match_pair else "",
                "matched_block_id": match_pair[1] if match_pair else "",
                "tube_count": sum(t_counts.values()),
                "targets": [{"target": k, "short": _short_dissect_comp(k), "count": v} for k, v in t_counts.items()],
            }
        )
        inner = ", ".join(f"{v} {_short_dissect_comp(k)}" for k, v in t_counts.items())
        summary_chunks.append(f"{src} ({inner})")

        if match_pair and match_pair in open_queues:
            cur_q = dict(open_queues[match_pair])
            rem_q = dict(cur_q)
            deductedHere = 0
            for raw_tg, cnt in t_counts.items():
                canon = _canon_dissect_comp(raw_tg)
                q_key = canon if canon in rem_q else (raw_tg.upper() if raw_tg.upper() in rem_q else "")
                if q_key and rem_q.get(q_key, 0) > 0:
                    take = min(rem_q[q_key], cnt)
                    rem_q[q_key] -= take
                    if rem_q[q_key] <= 0:
                        rem_q.pop(q_key, None)
                    deductedHere += take
            if deductedHere > 0:
                matched_queue_captures += deductedHere
                queue_deductions.append(
                    {
                        "project_slug": match_pair[0],
                        "block_id": match_pair[1],
                        "sample_source": src,
                        "deducted_captures": deductedHere,
                        "remaining_queue": rem_q,
                    }
                )

    strips_order: list[str] = []
    by_strip: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in tubes:
        sl = t["strip_label"]
        if sl not in by_strip:
            strips_order.append(sl)
        by_strip[sl].append(t)

    tube_count = len(tubes)
    strip_count = len(strips_order)
    source_count = len(source_order)
    prot_slug, prot_title = _resolve_smart3seq_lmd_protocol()

    suggested_title = (
        f"Smart-3SEQ2 — Microdissected Tissue "
        f"({tube_count} {'tube' if tube_count == 1 else 'tubes'} · {strip_count} {'strip' if strip_count == 1 else 'strips'})"
    )

    note_lines = [
        f"Samples ({tube_count} {'tube' if tube_count == 1 else 'tubes'} · {strip_count} {'strip' if strip_count == 1 else 'strips'} · {source_count} {'source' if source_count == 1 else 'sources'}): "
        + ", ".join(summary_chunks)
    ]
    for sl in strips_order:
        items_txt = []
        for t in by_strip[sl]:
            pos = f"{t['tube_order']}#{t['tube_number']}" if t["tube_number"] else t["tube_order"]
            meta_parts = []
            if t["area"]:
                meta_parts.append(f"{t['area']:,} µm²" if isinstance(t["area"], int) else f"{t['area']:,.1f} µm²")
            if t["remark"]:
                meta_parts.append(t["remark"])
            meta_str = f" ({', '.join(meta_parts)})" if meta_parts else ""
            items_txt.append(f"{pos} {t['sample_id']}{meta_str}")
        note_lines.append(f"[{sl}] " + " · ".join(items_txt))

    return {
        "filename": filename,
        "tube_count": tube_count,
        "strip_count": strip_count,
        "source_count": source_count,
        "strips": strips_order,
        "tubes": tubes,
        "source_groups": source_groups,
        "detected_project_slug": detected_proj_slug,
        "detected_project_name": detected_proj_name,
        "protocol_slug": prot_slug,
        "protocol_title": prot_title,
        "suggested_title": suggested_title,
        "suggested_duration_min": 180,
        "suggested_notes": "\n".join(note_lines),
        "matched_queue_captures": matched_queue_captures,
        "matched_queue_patients": len(queue_deductions),
        "queue_deductions": queue_deductions,
    }


def import_dissection_record_task(
    data: bytes,
    filename: str = "",
    scheduled_date: str | None = None,
    start_time: str = "",
    duration_min: int = 180,
    title: str = "",
    project_slug: str | None = None,
    protocol_slug: str | None = None,
    notes: str | None = None,
    deduct_dissection_queue: bool = False,
) -> dict[str, Any]:
    from . import db as _db

    parsed = parse_dissection_record(data=data, filename=filename)
    eff_proj = (
        (project_slug.strip() or None)
        if project_slug is not None
        else (parsed["detected_project_slug"] or None)
    )
    eff_prot = (
        protocol_slug.strip()
        if protocol_slug is not None
        else parsed["protocol_slug"]
    )
    eff_title = (title or "").strip() or parsed["suggested_title"]
    eff_notes = notes if notes is not None else parsed["suggested_notes"]

    task = _db.create_task(
        title=eff_title,
        scheduled_date=scheduled_date or _db.today_iso(),
        start_time=start_time,
        duration_min=int(duration_min or 180),
        project_slug=eff_proj,
        protocol_slug=eff_prot,
        notes=eff_notes,
    )

    deducted_patients = 0
    if deduct_dissection_queue and parsed["queue_deductions"]:
        for qd in parsed["queue_deductions"]:
            _db.upsert_rnaseq_block_status(
                project_slug=qd["project_slug"],
                block_id=qd["block_id"],
                dissection_queue=qd["remaining_queue"],
            )
            deducted_patients += 1

    return {
        "task": task,
        "parsed": parsed,
        "deducted_queue_patients": deducted_patients,
    }
