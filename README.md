# KLTN

Pipeline trich xuat va kiem tra so ke quyên gop.

## Du lieu

- `data/raw/pdf/`: PDF goc, khong commit.
- `data/raw/github/`: CSV nguyen ban tu GitHub, khong sua.
- `data/interim/extracted/`: CSV trich tu PDF.
- `data/interim/extracted_b1/`: CSV trich tu PDF nhom B1, tach rieng khoi VCB.
- `data/interim/extracted_b1_vietin_17_candidate/`: Vietinbank 17/09, tach rieng de ra soat giao voi sao ke 16/09.
- `reports/coverage/`: bao cao coverage cu.
- `reports/coverage_b1/`: bao cao coverage rieng cho nhom B1.
- `reports/coverage_b1_vietin_17_candidate/`: coverage rieng cho PDF Vietinbank ngay 17/09.
- `archive/`: du lieu cu va ban da sua.

## Cau hinh moi truong

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Trich PDF

```powershell
.\.venv\Scripts\python.exe src\pdf2csv_saoke.py convert file.pdf --outdir data\interim\extracted
```

## Phan tich CSV

```powershell
.\.venv\Scripts\python.exe src\profile_sao_ke.py --input data\raw\github --output reports\coverage
```
