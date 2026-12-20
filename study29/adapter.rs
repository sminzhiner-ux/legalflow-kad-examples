//! Одноразовый вход адаптера. Только каталог копий и пустой каталог ответов.
use std::fs;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut count = 0;
    for entry in fs::read_dir("/blind")? {
        let path = entry?.path();
        let data = fs::read(&path)?;
        let name = path.file_stem().ok_or("Нет номера")?;
        let first = serde_json::to_vec(&legalflow_pdf::read(&data)?)?;
        let second = serde_json::to_vec(&legalflow_pdf::read(&data)?)?;
        if first != second {
            return Err("Различаются повторы".into());
        }
        fs::write(std::path::Path::new("/answers").join(name), first)?;
        count += 1;
    }
    if count != 301 {
        return Err("Изменился состав".into());
    }
    Ok(())
}
