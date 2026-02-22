import pandas as pd
import json

# 入力ファイル名の定義
FILE_VAR_LIST = 'B1地域調査_個票データ変数リスト.csv'
FILE_PREF_LIST = 'B1地域調査_個票データ変数リスト_都道府県.csv'
FILE_PLACE_LIST = 'B1地域調査_個票データ変数リスト_訪問地.csv'
# 出力ファイル名
OUTPUT_FILE = 'inbound_survey_metadata.json'

def create_integrated_json():
    """
    3つのCSVファイルを読み込み、単一の統合JSONファイルを生成する。
    """
    # 統合データのコンテナ
    integrated_data = {
        "variables": {},    # 変数定義と選択肢
        "prefectures": {},  # 都道府県コードマスタ
        "places": {}        # 訪問地コードマスタ
    }

    print("各ファイルの読み込みと変換を開始...")

    # --- 1. 変数リストの処理 ---
    try:
        df_var = pd.read_csv(FILE_VAR_LIST, encoding='utf-8')
    except:
        df_var = pd.read_csv(FILE_VAR_LIST, encoding='cp932')

    # カラム名の正規化（改行削除）
    df_var.columns = [c.replace('\n', '') for c in df_var.columns]
    
    current_var = None
    for _, row in df_var.iterrows():
        # 変数名がある行でエントリを作成
        if pd.notna(row['変数名']):
            current_var = str(row['変数名']).strip()
            integrated_data["variables"][current_var] = {
                "label": str(row['変数ラベル']).strip() if pd.notna(row['変数ラベル']) else "",
                "type": str(row['変数型']).strip() if pd.notna(row['変数型']) else "",
                "categories": {}
            }
        
        # 選択肢情報の追加
        code_col = next((c for c in df_var.columns if '選択肢' in c and '番号' in c), None)
        if code_col and pd.notna(row[code_col]):
            code = str(row[code_col]).strip().replace('.0', '')
            label = str(row['選択肢ラベル']).strip() if pd.notna(row['選択肢ラベル']) else ""
            
            if current_var:
                integrated_data["variables"][current_var]["categories"][code] = label

    # --- 2. 都道府県リストの処理 ---
    try:
        df_pref = pd.read_csv(FILE_PREF_LIST, encoding='utf-8')
    except:
        df_pref = pd.read_csv(FILE_PREF_LIST, encoding='cp932')

    for _, row in df_pref.iterrows():
        if pd.notna(row['番号']):
            code = str(row['番号']).strip().replace('.0', '')
            name = str(row['都道府県']).strip()
            integrated_data["prefectures"][code] = name

    # --- 3. 訪問地リストの処理 ---
    try:
        df_place = pd.read_csv(FILE_PLACE_LIST, encoding='utf-8')
    except:
        df_place = pd.read_csv(FILE_PLACE_LIST, encoding='cp932')

    # カラム名の特定（"訪問地コード2020～"など）
    place_code_col = next((c for c in df_place.columns if '訪問地コード' in c), None)

    for _, row in df_place.iterrows():
        if place_code_col and pd.notna(row[place_code_col]):
            code = str(row[place_code_col]).strip().replace('.0', '')
            integrated_data["places"][code] = {
                "name": str(row['訪問地名称']).strip(),
                "prefecture": str(row['都道府県名称']).strip(),
                "prefecture_id": str(row['都道府県番号']).strip().replace('.0', '')
            }

    # --- 保存 ---
    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        json.dump(integrated_data, f, ensure_ascii=False, indent=2)
    
    print(f"変換完了: {OUTPUT_FILE} を生成した。")

if __name__ == "__main__":
    create_integrated_json()